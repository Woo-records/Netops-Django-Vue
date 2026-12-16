"""RBAC 接口级权限。

原实现的问题：每个请求都 `request.user.role.values(...)` 全表拉一遍按钮权限，
再用 re.match 逐条比对，接口一多就是 N 次正则 + 每次都查库。

这里的做法：
1. 用户的 (正则, 方法集合) 编译一次后进缓存，命中后零查询。
2. 角色/菜单/按钮变更时 bump 全局版本号，缓存自然失效，不需要遍历清理。
3. 正则只编译一次，比对用已编译对象。
"""
import re

from django.core.cache import cache
from rest_framework.permissions import BasePermission, SAFE_METHODS

PERM_VERSION_KEY = "rbac:perm:version"
PERM_CACHE_TTL = 60 * 30
SUPER_ROLE_KEY = "super"
METHOD_MAP = {"GET": 0, "POST": 1, "PUT": 2, "DELETE": 3, "PATCH": 2, "OPTIONS": 0, "HEAD": 0}


def bump_permission_version():
    """权限数据变更后调用，让所有用户的权限缓存失效。"""
    try:
        cache.incr(PERM_VERSION_KEY)
    except ValueError:
        cache.set(PERM_VERSION_KEY, 1, None)


def _perm_version():
    return cache.get(PERM_VERSION_KEY) or 0


def is_superadmin(user):
    """是否按「超级管理员」对待。

    系统里超管有两套表达：Django 的 is_superuser（只有初始化生成的 root 账号）
    与 RBAC 的超级管理员角色（role.key == "super"，后台「用户管理」发下去的就是这个）。
    原代码只看 is_superuser，于是「新建账号 + 勾选超级管理员角色」的账号
    is_staff / is_superuser 都是 0，登录闸门直接按「无后台登录权限」拒掉。
    这里把两者合并，登录与各处越权判定统一走它。
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True  # Django 原生超管（init_data 生成的 root）
    if getattr(user, "pk", None) is None:
        return False
    key = "rbac:super:%s:%s" % (user.pk, _perm_version())
    cached = cache.get(key)
    if cached is not None:
        return cached
    flag = user.role.filter(key=SUPER_ROLE_KEY, status="1").exists()
    cache.set(key, flag, PERM_CACHE_TTL)
    return flag




def load_user_api_rules(user):
    """返回 [(compiled_pattern, {0,1,2,3}), ...]，结果进缓存。

    规则来源＝角色权限 ∪ 账号级直授权限（后者用于个别账号的高危操作放行）。
    """
    key = f"rbac:rules:{user.pk}:{_perm_version()}"
    rules = cache.get(key)
    if rules is not None:
        return rules

    rows = list(
        user.role.filter(status="1")
        .values_list("permission__api", "permission__method")
        .distinct()
    )
    rows += list(user.permission.values_list("api", "method"))
    rules = []
    for api, method in rows:
        if not api:
            continue
        pattern = re.compile(api.replace("{id}", r"[^/]+"), re.IGNORECASE)
        rules.append((pattern, method))
    cache.set(key, rules, PERM_CACHE_TTL)
    return rules


def user_permission_values(user):
    """登录/个人信息接口返回的权限标识集合（角色 ∪ 个人授权）。"""
    values = set(user.role.filter(status="1").values_list("permission__value", flat=True))
    values |= set(user.permission.values_list("value", flat=True))
    values.discard(None)
    return sorted(values)


def has_api_permission(user, path, method):
    if is_superadmin(user):
        return True
    numeric = METHOD_MAP.get(method.upper())
    if numeric is None:
        return False
    for pattern, allowed in load_user_api_rules(user):
        if pattern.match(path) and numeric == allowed:
            return True
    return False


class RBACPermission(BasePermission):
    message = "没有权限执行此操作"

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if is_superadmin(user):
            return True
        # 视图显式声明 allow_any / allow_authenticated 时跳过接口级校验
        if getattr(view, "permission_scope", None) in ("any", "authenticated"):
            return True
        return has_api_permission(user, request.path, request.method)


class IsSuperUser(BasePermission):
    message = "需要超级管理员权限"

    def has_permission(self, request, view):
        return is_superadmin(request.user)


class ReadOnly(BasePermission):
    def has_permission(self, request, view):
        return request.method in SAFE_METHODS
