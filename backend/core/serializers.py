"""序列化基类：统一时间格式 + 自动写审计字段。

原项目靠 `if field in self.fields.fields` 判断字段是否存在再赋值，字段一多很啰嗦；
这里改为按模型的 _meta 判断，判断一次即可，且不会因为序列化器没暴露字段而漏写。
"""
from rest_framework import serializers

AUDIT_FIELDS = ("creator", "modifier", "dept_belong_id")


class AuditSerializer(serializers.ModelSerializer):
    create_datetime = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True)
    update_datetime = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True)
    creator_name = serializers.SerializerMethodField(read_only=True)
    modifier_name = serializers.SerializerMethodField(read_only=True)

    def get_creator_name(self, obj) -> str | None:
        creator = getattr(obj, "creator", None)
        return getattr(creator, "name", None) or getattr(creator, "username", None)

    def get_modifier_name(self, obj) -> str | None:
        modifier = getattr(obj, "modifier", None)
        return getattr(modifier, "name", None) or getattr(modifier, "username", None)

    def to_representation(self, instance):
        """带 choices 的字段自动追加 xxx_display，前端不用再维护一份枚举文案。"""
        data = super().to_representation(instance)
        for field in instance._meta.concrete_fields:
            if field.choices:
                display = getattr(instance, f"get_{field.name}_display", None)
                data[f"{field.name}_display"] = display() if display else data.get(field.name)
        return data

    @property
    def _request_user(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user and user.is_authenticated:
            return user
        return None

    def _apply_audit(self, validated_data, creating):
        model_fields = {f.name for f in self.Meta.model._meta.get_fields()}
        user = self._request_user
        if not user:
            return validated_data
        if "modifier" in model_fields:
            validated_data["modifier"] = user
        if creating and "creator" in model_fields:
            validated_data["creator"] = user
        if creating and "dept_belong_id" in model_fields and not validated_data.get("dept_belong_id"):
            validated_data["dept_belong_id"] = getattr(user, "dept_id", None)
        return validated_data

    def create(self, validated_data):
        return super().create(self._apply_audit(validated_data, creating=True))

    def update(self, instance, validated_data):
        return super().update(instance, self._apply_audit(validated_data, creating=False))


class TreeSerializerMixin:
    """给需要 children 的树形结构用，避免每个模块重复写 get_children。"""

    def build_tree(self, items, parent_key="parent_id", id_key="id"):
        indexed = {item[id_key]: {**item, "children": []} for item in items}
        roots = []
        for node in indexed.values():
            parent = indexed.get(node.get(parent_key))
            (parent["children"] if parent else roots).append(node)
        return roots
