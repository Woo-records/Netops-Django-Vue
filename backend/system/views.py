"""系统管理视图。"""
from django.db import transaction
from django.db.models import Q
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet
from rest_framework.views import APIView

from core.exceptions import BizError
from core.oplog import write_operation_log
from core.filters import DataScopeFilter, get_dept_with_children
from core.pagination import ApiPagination
from core.permissions import (RBACPermission, IsSuperUser, bump_permission_version,
                             is_superadmin)
from core.response import ok
from core.viewsets import ResourceViewSet
from system.models import Dept, Dictionary, LoginLog, Menu, MenuButton, ModuleVisit, OperationLog, Role, User
from system.serializers import (
    DeptSerializer,
    DictionarySerializer,
    DictionaryWriteSerializer,
    LoginLogSerializer,
    MenuSerializer,
    MenuWriteSerializer,
    OperationLogSerializer,
    RoleSerializer,
    RoleWriteSerializer,
    UserSerializer,
    UserWriteSerializer,
)


def build_menu_tree(items, buttons_map=None):
    """一次遍历建树，避免递归查询。"""
    buttons_map = buttons_map or {}
    children = {}
    for item in items:
        children.setdefault(item.parent_id, []).append(item)
    roots = children.get(None, [])

    def attach(nodes):
        result = []
        for node in sorted(nodes, key=lambda n: (n.sort, n.id)):
            result.append({
                "id": node.id,
                "name": node.name,
                "parent": node.parent_id,
                "path": node.path,
                "component": node.component,
                "component_name": node.component_name,
                "icon": node.icon,
                "sort": node.sort,
                "visible": node.visible,
                "cache": node.cache,
                "is_link": node.is_link,
                "status": node.status,
                "buttons": buttons_map.get(node.id, []),
                "children": attach(children.get(node.id, [])),
            })
        return result

    return attach(roots)


class DeptsViewSet(ResourceViewSet):
    queryset = Dept.objects.all()
    serializer_class = DeptSerializer
    create_serializer_class = DeptSerializer
    update_serializer_class = DeptSerializer
    search_fields = ["name", "owner"]
    excel_fields = ("name", "owner", "phone", "status")

    @action(methods=["get"], detail=False)
    def tree(self, request):
        rows = list(self.get_queryset())
        indexed = {row.id: {**DeptSerializer(row).data, "children": []} for row in rows}
        roots = []
        for row in rows:
            node = indexed[row.id]
            parent = indexed.get(row.parent_id)
            (parent["children"] if parent else roots).append(node)
        return ok(roots)

    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        if obj.children.exists():
            raise BizError("请先删除下级部门")
        if User.objects.filter(dept=obj).exists():
            raise BizError("该部门下还有用户，无法删除")
        return super().destroy(request, *args, **kwargs)


class RolesViewSet(ResourceViewSet):
    queryset = Role.objects.prefetch_related("menu", "permission", "dept")
    serializer_class = RoleSerializer
    create_serializer_class = RoleWriteSerializer
    update_serializer_class = RoleWriteSerializer
    search_fields = ["name", "key"]

    def perform_create(self, serializer):
        serializer.save()
        bump_permission_version()

    def perform_update(self, serializer):
        serializer.save()
        bump_permission_version()

    def perform_destroy(self, instance):
        if instance.user_set.exists():
            raise BizError("该角色下还有用户，无法删除")
        instance.delete()
        bump_permission_version()

    @action(methods=["get"], detail=True)
    def detail_config(self, request, pk=None):
        role = self.get_object()
        return ok({
            "role": RoleSerializer(role).data,
            "menu_ids": list(role.menu.values_list("id", flat=True)),
            "permission_ids": list(role.permission.values_list("id", flat=True)),
            "dept_ids": list(role.dept.values_list("id", flat=True)),
        })


class MenusViewSet(ResourceViewSet):
    queryset = Menu.objects.prefetch_related("buttons")
    serializer_class = MenuSerializer
    create_serializer_class = MenuWriteSerializer
    update_serializer_class = MenuWriteSerializer
    search_fields = ["name", "path"]
    pagination_class = None  # 菜单量小，前端需要全量建树

    def perform_create(self, serializer):
        serializer.save()
        bump_permission_version()

    def perform_update(self, serializer):
        serializer.save()
        bump_permission_version()

    @action(methods=["get"], detail=False)
    def tree(self, request):
        menus = list(self.get_queryset())
        buttons_map = {}
        for button in MenuButton.objects.filter(menu__in=menus).values("id", "menu_id", "name", "value", "api"):
            buttons_map.setdefault(button["menu_id"], []).append({
                "id": button["id"], "name": button["name"], "value": button["value"], "api": button["api"],
            })
        return ok(build_menu_tree(menus, buttons_map))

    @extend_schema(summary="批量调整菜单排序", request={"application/json": {"type": "object"}})
    @action(methods=["post"], detail=False)
    def resort(self, request):
        """按前端拖拽/上下移后的顺序批量写回 sort。

        入参 {"items": [{"id": 1, "sort": 1}, ...]}，前端一次提交同一层级的完整顺序，
        后端只负责落库，不做业务推断。重复调用幂等。
        """
        items = request.data.get("items")
        if not isinstance(items, list) or not items:
            raise BizError("请提供排序数据")
        payload = []
        for item in items:
            try:
                payload.append((int(item["id"]), int(item["sort"])))
            except (KeyError, TypeError, ValueError):
                raise BizError("排序数据格式不正确，应为 {\"id\": 1, \"sort\": 1}")
        if len({mid for mid, _ in payload}) != len(payload):
            raise BizError("排序数据中有重复的菜单")

        menus = {m.id: m for m in Menu.objects.filter(id__in=[mid for mid, _ in payload])}
        changed = []
        with transaction.atomic():
            for mid, sort in payload:
                menu = menus.get(mid)
                if menu and menu.sort != sort:
                    menu.sort = sort
                    changed.append(menu)
            if changed:
                Menu.objects.bulk_update(changed, ["sort"])
        bump_permission_version()
        if changed:
            write_operation_log(request, module="菜单管理",
                                message=f"调整菜单排序：{len(changed)} 项")
        return ok({"updated": len(changed)}, msg="排序已保存")

    @action(methods=["get"], detail=False)
    def routes(self, request):
        """当前用户可见的路由 + 按钮权限标识，前端据此动态挂载路由。"""
        user = request.user
        queryset = Menu.objects.filter(status="1")
        if not is_superadmin(user):
            menu_ids = user.role.filter(status="1").values_list("menu_id", flat=True)
            queryset = queryset.filter(id__in=menu_ids)

        menus = list(queryset)
        buttons = MenuButton.objects.filter(menu__in=menus).values("menu_id", "name", "value")
        perm_map = {}
        for item in buttons:
            perm_map.setdefault(item["menu_id"], []).append(item["value"])

        def attach(nodes_by_parent, parent=None):
            result = []
            for node in sorted(nodes_by_parent.get(parent, []), key=lambda n: (n.sort, n.id)):
                if not node.visible:
                    continue
                result.append({
                    "id": node.id,
                    "path": node.path or "",
                    "name": node.component_name or f"menu-{node.id}",
                    "component": node.component,
                    "is_link": node.is_link,
                    "meta": {
                        "title": node.name,
                        "icon": node.icon,
                        "keepAlive": node.cache,
                    },
                    "perms": sorted(perm_map.get(node.id, [])),
                    "children": attach(nodes_by_parent, node.id),
                })
            return result

        index = {}
        for menu in menus:
            index.setdefault(menu.parent_id, []).append(menu)

        return ok({
            "menus": attach(index),
            "perms": sorted({value for values in perm_map.values() for value in values}),
        })


class DictionariesViewSet(ResourceViewSet):
    queryset = Dictionary.objects.prefetch_related("items")
    serializer_class = DictionarySerializer
    create_serializer_class = DictionaryWriteSerializer
    update_serializer_class = DictionaryWriteSerializer
    search_fields = ["name", "code"]
    pagination_class = None


class UsersViewSet(ResourceViewSet):
    queryset = User.objects.select_related("dept").prefetch_related("role")
    serializer_class = UserSerializer
    create_serializer_class = UserWriteSerializer
    update_serializer_class = UserWriteSerializer
    filterset_fields = ["is_active", "dept", "identity"]
    search_fields = ["username", "name", "mobile", "email"]
    ordering_fields = ["id", "username", "create_datetime"]
    excel_fields = ("username", "name", "mobile", "email", "is_active")
    # 新增账号必须填密码（表单星号 + 前端校验）；Excel 导入没有密码列，
    # 所以只进 form_required_fields，不污染 required_fields。
    form_required_fields = ("password",)

    # ------------------------------------------------ 提权防护
    # 只有超管能改这些字段：否则持有「编辑用户」按钮的人可以直接
    # 把自己/他人挂到超管角色，甚至写 is_staff —— 相当于一条自我提权通道。
    SUPER_ONLY_FIELDS = {"is_staff", "role", "permission"}

    def _guard_target(self, user, action_label):
        """非超管不能动超管账号（改密/授权/禁用/删除都会直接破坏管理员体系）。"""
        if user.is_superuser and not self.request.user.is_superuser:
            raise BizError(f"超级管理员账号不允许{action_label}")

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if is_superadmin(user) or getattr(self, "action", None) in ("me", "update_me"):
            return qs
        scopes = set(user.role.filter(status="1").values_list("data_range", flat=True))
        if 3 in scopes:
            return qs
        dept_ids = {user.dept_id} if user.dept_id else set()
        if 2 in scopes and user.dept_id:
            dept_ids = get_dept_with_children(user.dept_id)
        if 4 in scopes:
            dept_ids |= set(user.role.filter(status="1").values_list("dept__id", flat=True))
        return qs.filter(Q(dept_id__in=dept_ids) | Q(id=user.id))

    # get_serializer 拿不到请求上下文之外的信息，这里用 filter 包装器在入参层拦截
    def filter_superuser_fields(self, data):
        if is_superadmin(self.request.user):
            return data
        blocked = self.SUPER_ONLY_FIELDS & set(data)
        if blocked:
            raise BizError("角色/权限/管理员标志只能由超级管理员设置")
        return data

    def create(self, request, *args, **kwargs):
        self.filter_superuser_fields(request.data)
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self.filter_superuser_fields(request.data)
        instance = self.get_object()
        self._guard_target(instance, "编辑")
        return super().update(request, *args, **kwargs)

    # 用户表不开放批量更新：绕过序列化器校验与超管/目标账号保护会变成提权通道
    allow_batch_update = False

    def destroy(self, request, *args, **kwargs):
        self._guard_target(self.get_object(), "删除")
        return super().destroy(request, *args, **kwargs)

    @action(methods=["put"], detail=True)
    def reset_password(self, request, pk=None):
        user = self.get_object()
        self._guard_target(user, "重置密码")
        password = request.data.get("password") or ""
        from core.passwords import validate_password_strength

        validate_password_strength(password, user.username)
        user.set_password(password)
        user.save(update_fields=["password"])
        # 重置密码后强制该账号下线，避免旧会话继续可用
        if user.pk != request.user.pk:
            from django.core.cache import cache

            cache.delete(f"single-token:{user.pk}")
        message = "密码已重置" + ("，该账号需重新登录" if user.pk != request.user.pk else "")
        write_operation_log(request, module="用户管理",
                            message=f"重置系统用户密码：{user.username}")
        return ok(msg=message)

    @action(methods=["put"], detail=True)
    def set_permissions(self, request, pk=None):
        """账号级授权：设置该账号的角色 + 个人额外权限点。

        个人额外权限在角色之上叠加，用来解决「同一个角色里，只有某个账号需要
        拉黑设备 / 执行无线审计」这类场景，避免为此再建一堆角色。
        """
        user = self.get_object()
        self._guard_target(user, "授权")
        roles = request.data.get("role")
        permissions = request.data.get("permission")
        if roles is not None:
            new_roles = list(Role.objects.filter(pk__in=roles))
            user.role.set(new_roles)
            from system.serializers import sync_super_staff

            sync_super_staff(user, new_roles)
        if permissions is not None:
            user.permission.set(MenuButton.objects.filter(pk__in=permissions))
        bump_permission_version()

        # 权限变更后让该账号的现有会话失效：旧 token 对应的权限快照一律作废，
        # 必须重新登录才拿到新权限（自己改自己不踢，避免管理员把自己锁在外面）。
        if user.pk != request.user.pk:
            from django.core.cache import cache

            cache.delete(f"single-token:{user.pk}")
        return ok(msg="授权已保存" + ("，该账号需重新登录生效" if user.pk != request.user.pk else ""))

    @action(methods=["put"], detail=True)
    def toggle_active(self, request, pk=None):
        user = self.get_object()
        if user.pk == request.user.pk:
            raise BizError("不能禁用当前登录账号")
        self._guard_target(user, "禁用")
        user.is_active = not user.is_active
        user.save(update_fields=["is_active"])
        return ok({"is_active": user.is_active}, msg="已更新")


class OperationLogsViewSet(ResourceViewSet):
    queryset = OperationLog.objects.all()
    serializer_class = OperationLogSerializer
    permission_classes = [IsAuthenticated, RBACPermission, IsSuperUser]
    filterset_fields = ["method", "module"]
    search_fields = ["username", "path", "detail"]
    http_method_names = ["get"]
    pagination_class = ApiPagination


class LoginLogsViewSet(ResourceViewSet):
    queryset = LoginLog.objects.all()
    serializer_class = LoginLogSerializer
    permission_classes = [IsAuthenticated, RBACPermission, IsSuperUser]
    search_fields = ["username", "ip"]
    http_method_names = ["get"]


class ModuleVisitView(APIView):
    """首页「模块访问次数」：只返回有访问记录的业务模块。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        rows = ModuleVisit.objects.filter(count__gt=0).order_by("-count")[:20]
        return ok([{"path": row.path, "name": row.name, "count": row.count,
                    "last_visit": row.last_visit} for row in rows])
