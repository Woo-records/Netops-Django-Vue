"""表单元数据：从写序列化器推导「必填 / 类型 / 选项 / 长度」。

为什么要从后端推：前端 resources.js 里的 formFields 只是"排布顺序与标签"，
真正决定"能不能为空"的是序列化器。如果前端自己写 required，
后端加个必填字段、前端没同步，就会出现"没星号但提交报错"。

这里把 serializer 的事实吐给前端，前端只管排布，必填以接口为准。
"""
from django.db import models as django_fields
from rest_framework import serializers

# 审计与系统字段不进表单
SKIP_FIELDS = {
    "id", "creator", "modifier", "dept_belong", "dept_belong_id",
    "create_datetime", "update_datetime",
}
# 关联表下拉展示用哪个字段（按优先级找）
LABEL_CANDIDATES = ("name", "title", "username", "full_name", "account",
                    "device_name", "hostname", "code")


# system 内置模型不在插件注册表里（它们由 system/urls.py 直接注册），
# 不兜底的话关联字段的 related.resource 恒为 None，前端只能拿到
# "Dept object (1)" 这类 django 默认 __str__，下拉框全是错的。
SYSTEM_RESOURCES = {
    "Dept": "system/dept",
    "Role": "system/role",
    "Menu": "system/menu",
    "Dictionary": "system/dict",
}


def _resource_of(model):
    """模型 → 前端资源 key（前端据此拉下拉选项）。"""
    from core.registry import REGISTRY

    for meta in REGISTRY.values():
        if meta.model is model:
            return meta.key
    return SYSTEM_RESOURCES.get(model.__name__)


def _label_field(model):
    names = {f.name for f in model._meta.concrete_fields}
    for candidate in LABEL_CANDIDATES:
        if candidate in names:
            return candidate
    return "id"


def _field_type(field):
    # 密码框要排在最前：serializers.CharField(style={"input_type": "password"})
    # 前端据此渲染 show-password（掩码 + 小眼睛），否则当普通文本框明文回显。
    style = getattr(field, "style", None) or {}
    if isinstance(style, dict) and style.get("input_type") == "password":
        return "password"
    # 关联字段必须早于 choices 判断：DRF 给 RelatedField 自动生成 choices
    # （key=主键，label=模型默认 __str__），先判 choices 会把它们当成普通枚举，
    # 于是 options 变成 "Dept object (1)" 这种垃圾，前端又因 options 非空不去
    # 调 /options/ 拉真实名称。
    if isinstance(field, (serializers.ManyRelatedField, serializers.PrimaryKeyRelatedField)):
        return "select"
    if getattr(field, "choices", None):
        return "select"
    if isinstance(field, serializers.BooleanField):
        return "switch"
    if isinstance(field, (serializers.IntegerField, serializers.DecimalField, serializers.FloatField)):
        return "number"
    if isinstance(field, serializers.DateTimeField):
        return "datetime"
    if isinstance(field, serializers.DateField):
        return "date"
    if isinstance(field, serializers.CharField) and (getattr(field, "max_length", 0) or 0) > 255:
        return "textarea"
    return "input"


def _options_of(field):
    # 关联字段的 options 由前端按 related.resource 现拉，这里必须留空，
    # 否则前端看到非空 options 就不再请求下拉数据源。
    if isinstance(field, (serializers.ManyRelatedField, serializers.PrimaryKeyRelatedField)):
        return []
    choices = getattr(field, "choices", None)
    if not choices:
        return []
    return [{"label": str(label), "value": value} for value, label in choices.items()]


def _related_of(field):
    target = field
    if isinstance(field, serializers.ManyRelatedField):
        target = field.child_relation
    queryset = getattr(target, "queryset", None)
    model = getattr(queryset, "model", None)
    if model is None:
        return None
    return {"resource": _resource_of(model), "label_field": _label_field(model),
            "multiple": isinstance(field, serializers.ManyRelatedField)}


def apply_required(serializer, names=()):
    """把业务上必须填的字段标记为必填（只作用于接口校验，不改数据库）。"""
    if not names:
        return serializer
    # 列表序列化器（many=True）包了一层 ListSerializer，改其 .child 的字段并原样返回外层
    target = serializer.child if isinstance(serializer, serializers.ListSerializer) else serializer
    for name in names or ():
        field = target.fields.get(name)
        if field is None or getattr(field, "read_only", False):
            continue
        field.required = True
        field.allow_null = False
    return serializer


def describe_field(name, field, model_field=None, required=()):
    related = _related_of(field)
    default = getattr(field, "default", None)
    if default is serializers.empty or callable(default):
        default = None
    if default is None and model_field is not None:
        # 模型上声明了 default 时 DRF 只把 required 置 False，不带 default，这里补上，
        # 前端新增时就能预选（例如资产类型默认「交换机」）
        candidate = getattr(model_field, "default", None)
        if candidate is not django_fields.NOT_PROVIDED and not callable(candidate):
            default = candidate
    return {
        "name": name,
        "label": str(field.label or name),
        "required": bool(field.required) or name in (required or ()),
        "type": _field_type(field),
        "max_length": getattr(field, "max_length", None),
        "options": _options_of(field),
        "related": related,
        "default": default,
        "help_text": str(field.help_text or "") if getattr(field, "help_text", None) else "",
    }


def build_form_schema(serializer_class, required=()):
    """返回可直接驱动表单的字段描述列表（顺序与序列化器一致）。"""
    if serializer_class is None:
        return []
    serializer = serializer_class()
    model = getattr(getattr(serializer, "Meta", None), "model", None)
    model_fields = {f.name: f for f in model._meta.concrete_fields} if model else {}
    fields = []
    for name, field in serializer.fields.items():
        if name in SKIP_FIELDS or getattr(field, "read_only", False):
            continue
        fields.append(describe_field(name, field, model_fields.get(name), required))
    return fields


def schema_map(serializer_class):
    return {item["name"]: item for item in build_form_schema(serializer_class)}


__all__ = ["build_form_schema", "schema_map", "describe_field", "apply_required", "SKIP_FIELDS"]
