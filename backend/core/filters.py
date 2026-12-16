"""数据级权限过滤。

原实现把 mall / platformsettings / app_system_link 的模型 import 进来，
导致内核无法脱离业务复用。这里只依赖抽象字段 dept_belong_id，彻底解耦。
"""
from django.db.models import Q
from rest_framework.filters import BaseFilterBackend

from core.permissions import is_superadmin

SCOPE_SELF = 0
SCOPE_DEPT = 1
SCOPE_DEPT_AND_SUB = 2
SCOPE_ALL = 3
SCOPE_CUSTOM = 4


def get_dept_with_children(dept_id, cache_map=None):
    """一次查库拿到父子关系，避免原实现里递归 SQL。"""
    if cache_map is None:
        from system.models import Dept

        cache_map = {}
        for pk, parent in Dept.objects.values_list("id", "parent_id"):
            cache_map.setdefault(parent, []).append(pk)
    result, stack = {dept_id}, [dept_id]
    while stack:
        current = stack.pop()
        for child in cache_map.get(current, []):
            if child not in result:
                result.add(child)
                stack.append(child)
    return result


class DataScopeFilter(BaseFilterBackend):
    """只对继承 AuditModel 且带 dept_belong_id 的模型生效。"""

    def filter_queryset(self, request, queryset, view):
        user = request.user
        if not user or not user.is_authenticated or is_superadmin(user):
            return queryset
        if getattr(view, "ignore_data_scope", False):
            return queryset
        model = queryset.model
        if not hasattr(model, "dept_belong_id"):
            return queryset

        roles = user.role.filter(status="1").values_list("data_range", flat=True)
        scopes = set(roles)
        if not scopes:
            return queryset.filter(creator=user)
        if SCOPE_ALL in scopes:
            return queryset

        dept_id = getattr(user, "dept_id", None)
        if not dept_id:
            return queryset.filter(creator=user)

        if scopes == {SCOPE_SELF}:
            return queryset.filter(creator=user)
        if SCOPE_SELF in scopes:
            # 只要有一个角色是"仅本人"，取并集：本人数据 或 下属部门数据
            dept_ids = {dept_id}
            if SCOPE_DEPT_AND_SUB in scopes:
                dept_ids = get_dept_with_children(dept_id)
            return queryset.filter(Q(creator=user) | Q(dept_belong_id__in=dept_ids))

        dept_ids = {dept_id}
        if SCOPE_DEPT_AND_SUB in scopes:
            dept_ids = get_dept_with_children(dept_id)
        if SCOPE_CUSTOM in scopes:
            dept_ids |= set(user.role.filter(status="1").values_list("dept__id", flat=True))
        dept_ids.discard(None)
        return queryset.filter(dept_belong_id__in=dept_ids)
