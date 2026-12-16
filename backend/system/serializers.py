"""系统管理序列化器。"""
from django.contrib.auth.hashers import make_password
from django.db import transaction
from rest_framework import serializers

from core.serializers import AuditSerializer
from system.models import (
    Dept,
    Dictionary,
    DictionaryItem,
    LoginLog,
    Menu,
    MenuButton,
    OperationLog,
    Role,
    User,
)


class DeptSerializer(AuditSerializer):
    parent_name = serializers.CharField(source="parent.name", read_only=True, default=None)

    class Meta:
        model = Dept
        fields = ["id", "name", "parent", "parent_name", "sort", "owner", "phone", "status",
                  "create_datetime", "update_datetime"]

    def validate(self, attrs):
        parent = attrs.get("parent")
        if parent and self.instance and parent.pk == self.instance.pk:
            raise serializers.ValidationError("上级部门不能是自己")
        return attrs


class MenuButtonSerializer(serializers.ModelSerializer):
    method_display = serializers.CharField(source="get_method_display", read_only=True)

    class Meta:
        model = MenuButton
        fields = ["id", "menu", "name", "value", "api", "method", "method_display"]


class MenuSerializer(serializers.ModelSerializer):
    buttons = MenuButtonSerializer(many=True, read_only=True)
    parent_name = serializers.CharField(source="parent.name", read_only=True, default=None)

    class Meta:
        model = Menu
        fields = ["id", "name", "parent", "parent_name", "icon", "sort", "path", "component",
                  "component_name", "visible", "cache", "is_link", "status", "buttons",
                  "create_datetime", "update_datetime"]


class MenuWriteSerializer(serializers.ModelSerializer):
    """新增/修改菜单时顺带提交按钮权限，避免前端先建菜单再建按钮的两段式。"""

    buttons = MenuButtonSerializer(many=True, required=False)

    class Meta:
        model = Menu
        fields = ["id", "name", "parent", "icon", "sort", "path", "component", "component_name",
                  "visible", "cache", "is_link", "status", "buttons"]

    @transaction.atomic
    def create(self, validated_data):
        buttons = validated_data.pop("buttons", [])
        menu = super().create(validated_data)
        for item in buttons:
            MenuButton.objects.create(menu=menu, **{k: v for k, v in item.items() if k != "id"})
        return menu

    @transaction.atomic
    def update(self, instance, validated_data):
        buttons = validated_data.pop("buttons", None)
        instance = super().update(instance, validated_data)
        if buttons is not None:
            existing = {b.id: b for b in instance.buttons.all()}
            keep = set()
            for item in buttons:
                button_id = item.pop("id", None)
                if button_id and button_id in existing:
                    for key, value in item.items():
                        setattr(existing[button_id], key, value)
                    existing[button_id].save()
                    keep.add(button_id)
                else:
                    keep.add(MenuButton.objects.create(menu=instance, **item).id)
            instance.buttons.exclude(id__in=keep).delete()
        return instance


class RoleSerializer(AuditSerializer):
    menu_ids = serializers.PrimaryKeyRelatedField(source="menu", many=True, read_only=True)
    permission_ids = serializers.PrimaryKeyRelatedField(source="permission", many=True, read_only=True)
    dept_ids = serializers.PrimaryKeyRelatedField(source="dept", many=True, read_only=True)
    user_count = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = ["id", "name", "key", "sort", "status", "data_range", "description",
                  "menu_ids", "permission_ids", "dept_ids", "user_count", "create_datetime"]

    def get_user_count(self, obj):
        return obj.user_set.count()


class RoleWriteSerializer(AuditSerializer):
    menu = serializers.PrimaryKeyRelatedField(queryset=Menu.objects.all(), many=True, required=False)
    permission = serializers.PrimaryKeyRelatedField(queryset=MenuButton.objects.all(), many=True,
                                                    required=False)
    dept = serializers.PrimaryKeyRelatedField(queryset=Dept.objects.all(), many=True, required=False)

    class Meta:
        model = Role
        fields = ["id", "name", "key", "sort", "status", "data_range", "description",
                  "menu", "permission", "dept"]
        extra_kwargs = {"key": {"required": True}}


class UserSerializer(AuditSerializer):
    dept_name = serializers.CharField(source="dept.name", read_only=True, default=None)
    role_ids = serializers.PrimaryKeyRelatedField(source="role", many=True, read_only=True)
    role_names = serializers.SerializerMethodField()
    is_active_display = serializers.SerializerMethodField()
    # 账号级直授权限（菜单按钮 id + 标识），供"账号管理 → 权限"抽屉回显
    permission_ids = serializers.PrimaryKeyRelatedField(source="permission", many=True, read_only=True)
    permission_values = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "name", "nickname", "mobile", "email", "avatar", "gender",
                  "identity", "dept", "dept_name", "role_ids", "role_names", "permission_ids",
                  "permission_values", "is_active",
                  "is_active_display", "is_staff", "is_superuser", "last_login",
                  "create_datetime", "update_datetime"]

    def get_role_names(self, obj):
        return [role.name for role in obj.role.all()]

    def get_permission_values(self, obj):
        return sorted(set(obj.permission.values_list("value", flat=True)) - {None})

    def get_is_active_display(self, obj):
        return "正常" if obj.is_active else "禁用"


def sync_super_staff(user, roles=None):
    """让 is_staff 与「超级管理员角色」保持一致。

    is_staff 是后台登录闸门，但新建/编辑用户的表单与序列化器都没有暴露它，
    只有角色多选。于是「勾了超级管理员角色」的账号仍然是 staff=0，登录被拒。
    这里在角色落库后回写一次，保证 DB 状态与角色语义不分叉（is_superuser 账号不动）。
    """
    if getattr(user, "is_superuser", False):
        return
    if roles is None:
        want = user.role.filter(key="super", status="1").exists()
    else:
        role_ids = [getattr(r, "pk", r) for r in roles]
        want = bool(role_ids) and user.role.filter(
            pk__in=role_ids, key="super", status="1").exists()
    if bool(user.is_staff) != bool(want):
        user.is_staff = bool(want)
        user.save(update_fields=["is_staff"])


class UserWriteSerializer(AuditSerializer):
    # label/style 是表单元数据：前端据此把框渲染成掩码输入（show-password），
    # 不给 style 时 form_schema 只能推成普通 input，密码就明文显示了。
    password = serializers.CharField(write_only=True, required=False, allow_blank=True,
                                     label="密码", style={"input_type": "password"},
                                     help_text="新增时必填；编辑时留空表示不修改")
    role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all(), many=True, required=False,
                                              label="角色")
    permission = serializers.PrimaryKeyRelatedField(queryset=MenuButton.objects.all(), many=True,
                                                    required=False)

    class Meta:
        model = User
        fields = ["id", "username", "name", "nickname", "mobile", "email", "avatar", "gender",
                  "identity", "dept", "role", "permission", "password", "is_active", "is_staff"]

    def validate_username(self, value):
        qs = User.objects.filter(username=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("账号已存在")
        return value

    def validate(self, attrs):
        """新增/改密时校验密码强度（编辑留空表示不修改，跳过）。"""
        from core.exceptions import BizError
        from core.passwords import validate_password_strength

        password = attrs.get("password") or ""
        if not password and self.instance is None:
            # 新增必须给初始密码：否则 create() 会 set_unusable_password()，
            # 账号建出来就登不进去（表现为「登录失败」而不是「没填密码」）。
            raise serializers.ValidationError({"password": "新增账号必须设置初始密码"})
        if password:
            username = attrs.get("username") or getattr(self.instance, "username", "")
            try:
                validate_password_strength(password, username)
            except BizError as exc:
                raise serializers.ValidationError({"password": exc.detail})
        return attrs

    def _hash(self, validated_data):
        password = validated_data.pop("password", "") or ""
        if password:
            validated_data["password"] = make_password(password)
        return validated_data

    def create(self, validated_data):
        from core.permissions import bump_permission_version

        roles = validated_data.pop("role", [])
        permissions = validated_data.pop("permission", [])
        password = validated_data.pop("password", "")
        user = User(**validated_data)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save()
        user.role.set(roles)
        user.permission.set(permissions)
        sync_super_staff(user, roles)
        bump_permission_version()
        return user

    def update(self, instance, validated_data):
        from core.permissions import bump_permission_version

        roles = validated_data.pop("role", None)
        permissions = validated_data.pop("permission", None)
        instance = super().update(instance, self._hash(validated_data))
        if roles is not None:
            instance.role.set(roles)
            sync_super_staff(instance, roles)
        if permissions is not None:
            instance.permission.set(permissions)
        # 账号角色/直授权限变化后，接口权限缓存必须立即失效
        bump_permission_version()
        return instance


class DictionaryItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = DictionaryItem
        fields = ["id", "label", "value", "sort", "status"]


class DictionarySerializer(AuditSerializer):
    items = DictionaryItemSerializer(many=True, read_only=True)

    class Meta:
        model = Dictionary
        fields = ["id", "name", "code", "status", "description", "items", "create_datetime"]


class DictionaryWriteSerializer(serializers.ModelSerializer):
    items = DictionaryItemSerializer(many=True, required=False)

    class Meta:
        model = Dictionary
        fields = ["id", "name", "code", "status", "description", "items"]

    @transaction.atomic
    def create(self, validated_data):
        items = validated_data.pop("items", [])
        dictionary = super().create(validated_data)
        for item in items:
            DictionaryItem.objects.create(dictionary=dictionary, **{k: v for k, v in item.items() if k != "id"})
        return dictionary

    @transaction.atomic
    def update(self, instance, validated_data):
        items = validated_data.pop("items", None)
        instance = super().update(instance, validated_data)
        if items is not None:
            existing = {i.id: i for i in instance.items.all()}
            keep = set()
            for item in items:
                item_id = item.pop("id", None)
                if item_id and item_id in existing:
                    for key, value in item.items():
                        setattr(existing[item_id], key, value)
                    existing[item_id].save()
                    keep.add(item_id)
                else:
                    keep.add(DictionaryItem.objects.create(dictionary=instance, **item).id)
            instance.items.exclude(id__in=keep).delete()
        return instance


class OperationLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = OperationLog
        fields = ["id", "username", "module", "method", "path", "body", "ip", "agent",
                  "status_code", "detail", "create_datetime"]


class LoginLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = LoginLog
        fields = ["id", "username", "ip", "agent", "success", "message", "create_datetime"]
