"""统一资源视图集。

一个业务模块只需要声明 queryset / serializer / 过滤字段，就自动拥有：
列表（搜索+排序+分页+数据权限）、详情、新增、修改、单删、批量删、
批量删除、Excel 导入、Excel 导出。

原项目这些能力散落在每个 app 里各写一遍（导入导出尤为重复），
现在全部收敛到这里，模块侧只描述"数据长什么样"。
"""
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet
from django_filters.rest_framework import DjangoFilterBackend

from core.excel import excel_response, export_workbook, import_rows, template_workbook
from core.exceptions import BizError
from core.filters import DataScopeFilter
from core.formmeta import apply_required, build_form_schema
from core.oplog import write_operation_log
from core.permissions import RBACPermission
from core.response import ApiResponse, ok, page_data


class ResourceViewSet(ModelViewSet):
    # ---- 子类可覆盖的声明 ----
    create_serializer_class = None
    update_serializer_class = None
    list_serializer_class = None
    filterset_fields = ()
    search_fields = ()
    ordering_fields = "__all__"
    ordering = ("-id",)
    select_related_fields = ()
    prefetch_related_fields = ()
    excel_fields = ()
    excel_filename = "数据.xlsx"
    import_serializer_class = None
    # 导入查重字段组：默认用模型唯一约束；模型不设唯一约束时可显式指定
    # （如资产按序列号查重——堆叠设备允许同管理IP多行）。None/空/"-" 不参与查重。
    import_dedup_fields = None
    # 业务必填（接口层校验 + 表单星号 + 模板标注统一取自这里）
    required_fields = ()
    # 仅表单必填（不影响 Excel 导入/模板，也不影响接口校验）：
    # 典型场景是「新增账号必须填初始密码」，但导入模板里没有密码列。
    form_required_fields = None
    ignore_data_scope = False
    # 接口级权限由 RBAC 接管；新增模块若不配按钮权限，可设为 "authenticated"
    permission_scope = None
    # batch_update 永远不允许直接写的字段：口令/提权标志/权限关联/审计归属
    batch_update_exclude = {
        "id", "create_datetime", "update_datetime", "creator", "modifier",
        "dept_belong_id", "password", "is_superuser", "is_staff", "is_active",
        "role", "permission", "username",
    }
    # 敏感资源（如用户表）可整表关闭批量更新
    allow_batch_update = True

    permission_classes = [IsAuthenticated, RBACPermission]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter, DataScopeFilter]
    http_method_names = ["get", "post", "put", "delete", "patch", "head", "options"]

    # ---- 查询优化 ----
    def get_queryset(self):
        qs = super().get_queryset()
        # 审计字段是外键，列表里不 select_related 会退化成 N+1（每行各查一次用户）
        model_fields = {f.name for f in qs.model._meta.get_fields()}
        auto_related = [name for name in ("creator", "modifier") if name in model_fields]
        related = list(self.select_related_fields) + auto_related
        if related:
            qs = qs.select_related(*related)
        if self.prefetch_related_fields:
            qs = qs.prefetch_related(*self.prefetch_related_fields)
        return qs

    def get_serializer_class(self):
        per_action = getattr(self, f"{self.action}_serializer_class", None)
        if per_action:
            return per_action
        return super().get_serializer_class()

    def get_serializer(self, *args, **kwargs):
        kwargs.setdefault("context", self.get_serializer_context())
        serializer = super().get_serializer(*args, **kwargs)
        # required_fields 只约束「新增」：编辑是部分更新，允许只传改动的字段。
        # update 传的是 serializer(instance, data=...)，instance 是第一个位置参数。
        first = args[0] if args else kwargs.get("instance")
        if first is not None and not isinstance(first, (list, tuple)):
            return serializer          # 编辑：不加必填约束
        if kwargs.get("many"):
            return serializer          # 列表：不加必填约束
        return apply_required(serializer, self.required_fields)

    # ---- CRUD ----
    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            data = self.get_serializer(page, many=True).data
            page_no, page_limit, total = self.paginator.page_meta(request)
            return ApiResponse(data=page_data(page_no, page_limit, total, data))
        return ok(self.get_serializer(queryset, many=True).data)

    def retrieve(self, request, *args, **kwargs):
        return ok(self.get_serializer(self.get_object()).data)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return ok(serializer.data, msg="新增成功")

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return ok(serializer.data, msg="更新成功")

    def destroy(self, request, *args, **kwargs):
        """兼容 /api/x/1,2,3/ 批量删除。"""
        lookup = kwargs.get(self.lookup_url_kwarg or self.lookup_field, "")
        ids = [i for i in str(lookup).split(",") if i]
        queryset = self.get_queryset().filter(pk__in=ids)
        if not queryset.exists():
            raise BizError("数据不存在或已被删除")
        deleted = queryset.count()
        # 子类重写过 perform_destroy（如资产要拦住有历史记录的删除）时逐个走钩子，
        # 否则直接批量删，避免大表逐条 delete 变慢
        if type(self).perform_destroy is ResourceViewSet.perform_destroy:
            queryset.delete()
        else:
            for obj in list(queryset):
                self.perform_destroy(obj)
        return ok(msg=f"已删除 {deleted} 条")

    # ---- 批量操作 ----
    @extend_schema(summary="批量删除", request={"application/json": {"type": "object"}})
    @action(methods=["delete"], detail=False)
    def multiple_delete(self, request):
        keys = request.data.get("keys") or request.data.get("ids") or []
        if not keys:
            raise BizError("请先选择要删除的数据")
        queryset = self.get_queryset().filter(pk__in=keys)
        count = queryset.count()
        with transaction.atomic():
            # 子类重写了 perform_destroy（如资产要闭环告警、海外账号要回收权限）时
            # 必须逐个走钩子，否则批量删除会绕过这些副作用，和单条删除行为不一致
            if type(self).perform_destroy is ResourceViewSet.perform_destroy:
                queryset.delete()
            else:
                for obj in list(queryset):
                    self.perform_destroy(obj)
        return ok(msg=f"已删除 {count} 条")

    @extend_schema(summary="批量更新", request={"application/json": {"type": "object"}})
    @action(methods=["put"], detail=False)
    def batch_update(self, request):
        if not self.allow_batch_update:
            raise BizError("该模块不支持批量更新，请逐条编辑")
        keys = request.data.get("keys") or request.data.get("ids") or []
        values = request.data.get("values") or {}
        if not keys or not isinstance(values, dict) or not values:
            raise BizError("请提供 keys 与 values")
        # 只允许写「编辑接口本身可写」的普通业务字段，避免绕过序列化器校验
        # 顺手写 password / is_superuser / 审计字段（曾是可提权通道）。
        model = self.get_queryset().model
        concrete = {f.name for f in model._meta.concrete_fields}
        serializer_class = self.get_serializer_class()
        writable = set()
        try:
            writable = {name for name, field in serializer_class().fields.items()
                        if not getattr(field, "read_only", False)}
        except Exception:  # noqa: BLE001 序列化器异常时退回模型字段
            writable = set(concrete)
        allowed = (writable & concrete) - self.batch_update_exclude
        payload = {k: v for k, v in values.items() if k in allowed}
        if payload and "update_datetime" in concrete:
            payload["update_datetime"] = timezone.now()
        if not payload:
            raise BizError("没有可更新的字段")
        with transaction.atomic():
            updated = self.get_queryset().filter(pk__in=keys).update(**payload)
        return ok(msg=f"已更新 {updated} 条")

    # ---- Excel ----
    @action(methods=["get"], detail=False)
    def options(self, request):
        """把模型上的 choices 一次性吐给前端，筛选下拉不必在前端硬编码。"""
        model = self.get_queryset().model
        payload = {}
        for field in model._meta.concrete_fields:
            if field.choices:
                payload[field.name] = [
                    {"label": str(label), "value": value} for value, label in field.choices
                ]
        return ok(payload)

    @action(methods=["get"], detail=False)
    def export_excel(self, request):
        if not self.excel_fields:
            raise BizError("该模块未配置导出字段")
        queryset = self.filter_queryset(self.get_queryset())
        ids = request.query_params.get("ids")
        if ids:
            queryset = queryset.filter(pk__in=[i for i in ids.split(",") if i])
        buffer = export_workbook(self.get_queryset().model, queryset, self.excel_fields,
                                 sheet_title=self.excel_filename.rsplit(".", 1)[0])
        model_name = str(self.get_queryset().model._meta.verbose_name)
        write_operation_log(
            request, module=str(model_name)[:50],
            message=f"导出Excel：{model_name} {queryset.count()} 条 → {self.excel_filename}",
            status_code=200)
        return excel_response(buffer, self.excel_filename)

    @action(methods=["post"], detail=False)
    def import_excel(self, request):
        upload = request.FILES.get("file")
        if not upload:
            raise BizError("请上传 Excel 文件")
        if not upload.name.lower().endswith((".xlsx", ".xlsm")):
            raise BizError("仅支持 .xlsx 文件")
        serializer_class = self.import_serializer_class or self.get_serializer_class()
        result = import_rows(self.get_queryset().model, upload, serializer_class,
                             request=request, required=self.required_fields,
                             dedup_fields=getattr(self, "import_dedup_fields", None))
        created = result.get("created", 0)
        skipped = result.get("skipped", 0)
        errors = result.get("errors", [])

        model_name = str(self.get_queryset().model._meta.verbose_name)
        module = getattr(self, "basename", "") or (
            request.path.split("/")[2] if request.path.count("/") > 2 else "")
        if errors:
            message = (f"导入「{upload.name}」到{model_name}失败：{len(errors)} 行全部有误"
                       if created == 0 else
                       f"导入「{upload.name}」到{model_name}部分失败："
                       f"成功 {created} 条，跳过 {skipped} 条")
            # 逐行错误全量落到操作日志：前端弹窗只给概览，排查细节看日志
            write_operation_log(request, module=module, message=message,
                                detail="\n".join(errors),
                                status_code=400 if created == 0 else 200)
            return ok({
                "count": created,
                "skipped": skipped,
                "errors": errors,
            }, msg=f"{message}（明细已记录到「系统设置 → 操作日志」）")

        write_operation_log(request, module=module,
                            message=f"导入「{upload.name}」到{model_name}成功 {created} 条",
                            status_code=200)
        return ok({"count": created}, msg=f"成功导入 {created} 条")

    @action(methods=["get"], detail=False)
    def export_template(self, request):
        """下载导入模板：表头 + 必填标色 + 填写说明 sheet。

        子类可声明 template_fields 裁剪模板列（如账号创建不需要 VPN组/状态列），
        未声明时退回 excel_fields。
        """
        fields = getattr(self, "template_fields", None) or self.excel_fields
        if not fields:
            raise BizError("该模块未配置导入字段")
        serializer_class = self.import_serializer_class or self.create_serializer_class \
            or self.get_serializer_class()
        buffer = template_workbook(self.get_queryset().model, fields,
                                   serializer_class=serializer_class,
                                   required=self.required_fields)
        name = f"{self.get_queryset().model._meta.verbose_name}导入模板.xlsx"
        return excel_response(buffer, name)

    @action(methods=["get"], detail=False)
    def form_schema(self, request):
        """表单元数据：哪些必填、什么类型、下拉可选值，全部以序列化器为准。"""
        serializer_class = self.create_serializer_class or self.get_serializer_class()
        required = self.required_fields if self.form_required_fields is None \
            else self.form_required_fields
        return ok(build_form_schema(serializer_class, required=required))


__all__ = ["ResourceViewSet", "status"]
