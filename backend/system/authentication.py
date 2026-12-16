"""单点登录校验：同一账号只允许一处在线。

原项目把 token 写进 Redis 却没有任何地方校验，等于白存。
这里用 JWT 的 jti 与缓存中的 jti 对比，登录新设备即挤掉旧设备。
"""
from django.conf import settings
from django.core.cache import cache
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication

SINGLE_KEY = "single-token:{}"


class SingleTokenScheme(OpenApiAuthenticationExtension):
    """让接口文档正确显示 Bearer 鉴权。"""

    target_class = "system.authentication.SingleTokenAuthentication"
    name = "jwtAuth"

    def get_security_definition(self, auto_schema):
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}


class SingleTokenAuthentication(JWTAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None or not settings.SINGLE_TOKEN:
            return result
        user, token = result
        expected = cache.get(SINGLE_KEY.format(user.pk))
        # 缓存丢失（如重启且用本地缓存）时放行，避免误锁死用户
        if expected and expected != token.get("jti"):
            raise AuthenticationFailed("账号已在其他设备登录")
        return result
