"""认证相关视图：验证码 / 登录 / 登出 / 刷新 / 当前用户。

原项目的登录序列化器在 validate 里手工 check_password 之后又调用
super().validate() 二次校验，且错误分支直接 return 裸 dict 绕过统一响应。
这里重写为一条清晰路径，并把登录日志、单点登录收敛在同一处。
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from core.captcha import generate_captcha, verify_captcha
from core.exceptions import BizError
from core.permissions import is_superadmin
from core.response import ok
from system.models import LoginLog
from system.serializers import UserSerializer

User = get_user_model()
SINGLE_KEY = "single-token:{}"

# 登录失败锁定：同一账号 5 次失败锁 10 分钟；同一 IP 20 次失败锁 10 分钟。
# 图形验证码能挡住脚本爆破，但验证码接口本身不需要认证，仍可能被 OCR 打穿，
# 所以再叠一层计数锁定（Redis/本地缓存都可，多 worker 下共享）。
FAIL_WINDOW = 15 * 60
FAIL_MAX_USER = 5
FAIL_MAX_IP = 20
FAIL_LOCK_SECONDS = 10 * 60


def _client_ip(request):
    """真实客户端 IP。

    优先 X-Real-IP：nginx 用 $remote_addr 覆盖写入，无法被客户端伪造；
    X-Forwarded-For 是「已有值 + remote_addr」拼接，客户端自己塞的假 IP 会排在首位，
    直接取首段等于让攻击者随便伪造来源 IP（绕过按 IP 的锁定、污染登录日志）。
    """
    return (request.META.get("HTTP_X_REAL_IP")
            or (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[-1].strip()
            or request.META.get("REMOTE_ADDR")
            or "")[:64]


def _fail_key(kind, value):
    return f"login:{kind}:{str(value).lower()}"


def _lock_remaining(key):
    """返回剩余锁定秒数；未锁定返回 0。"""
    return int(cache.get(key) or 0)


def _record_failure(request, username):
    ip = _client_ip(request)
    pairs = ((_fail_key("fail-user", username), FAIL_MAX_USER),
             (_fail_key("fail-ip", ip), FAIL_MAX_IP))
    for key, limit in pairs:
        # add() 只在键不存在时写入并带过期时间；已存在则计数 +1
        if cache.add(key, 1, FAIL_WINDOW):
            count = 1
        else:
            try:
                count = cache.incr(key)
            except ValueError:      # 键刚好过期（竞态），重新起算
                cache.set(key, 1, FAIL_WINDOW)
                count = 1
        if count >= limit:
            cache.set(f"{key}:lock", FAIL_LOCK_SECONDS, FAIL_LOCK_SECONDS)


def _clear_failure(request, username):
    cache.delete(_fail_key("fail-user", username))
    cache.delete(f"{_fail_key('fail-user', username)}:lock")
    cache.delete(_fail_key("fail-ip", _client_ip(request)))


def _ensure_not_locked(request, username):
    for key in (_fail_key("fail-user", username), _fail_key("fail-ip", _client_ip(request))):
        remain = _lock_remaining(f"{key}:lock")
        if remain:
            raise BizError(f"登录失败次数过多，请 {max(1, remain // 60)} 分钟后再试", code=4003)


def _issue_token(user):
    refresh = RefreshToken.for_user(user)
    refresh["name"] = user.display_name
    refresh["username"] = user.username
    access = refresh.access_token
    if settings.SINGLE_TOKEN:
        ttl = int(settings.SIMPLE_JWT["ACCESS_TOKEN_LIFETIME"].total_seconds())
        cache.set(SINGLE_KEY.format(user.pk), str(access["jti"]), ttl)
    return str(access), str(refresh)


class CaptchaView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(summary="获取图形验证码", responses={200: dict})
    def get(self, request):
        key, image = generate_captcha()
        return ok({"key": key, "image": image, "enabled": settings.CAPTCHA_ENABLED})


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(summary="账号密码登录", request=dict, responses={200: dict})
    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        if not username or not password:
            raise BizError("请输入账号和密码")

        # 先看锁定状态：已锁定就别再浪费验证码与数据库查询
        _ensure_not_locked(request, username)

        if settings.CAPTCHA_ENABLED:
            if not verify_captcha(request.data.get("captchaKey"), request.data.get("captcha")):
                raise BizError("图形验证码错误或已过期")

        user = User.objects.filter(username=username).first()
        log_base = {"username": username, "ip": _client_ip(request),
                    "agent": request.META.get("HTTP_USER_AGENT", "")[:200]}

        if not user or not user.check_password(password):
            _record_failure(request, username)
            LoginLog.objects.create(success=False, message="账号或密码错误", **log_base)
            raise BizError("账号或密码错误")
        if not user.is_active:
            LoginLog.objects.create(success=False, message="账号已禁用", **log_base)
            raise BizError("该账号已被禁用，请联系管理员")
        if not (user.is_staff or is_superadmin(user)):
            LoginLog.objects.create(success=False, message="无后台登录权限", **log_base)
            raise BizError("该账号没有后台登录权限")

        _clear_failure(request, username)
        access, refresh = _issue_token(user)
        LoginLog.objects.create(success=True, message="登录成功", **log_base)
        User.objects.filter(pk=user.pk).update(last_login=timezone.now())
        return ok({
            "access": access,
            "refresh": refresh,
            "user": UserSerializer(user).data,
            "perms": self._perms(user),
        }, msg="登录成功")

    @staticmethod
    def _perms(user):
        from core.permissions import user_permission_values

        if is_superadmin(user):
            return ["*:*:*"]
        return user_permission_values(user)


class RefreshView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(summary="刷新 token", request=dict, responses={200: dict})
    def post(self, request):
        token = request.data.get("refresh")
        if not token:
            raise BizError("缺少 refresh token")
        try:
            data = TokenRefreshSerializer().validate({"refresh": token})
        except TokenError:
            raise BizError("登录已失效，请重新登录", code=4001)
        # 刷新会生成新的 jti，必须同步到单点登录缓存：
        # 否则下一请求会被判成「账号已在其他设备登录」，前端就会反复刷新（请求风暴）。
        if settings.SINGLE_TOKEN:
            access = AccessToken(data["access"])
            cache.set(
                SINGLE_KEY.format(access["user_id"]),
                str(access["jti"]),
                int(settings.SIMPLE_JWT["ACCESS_TOKEN_LIFETIME"].total_seconds()),
            )
        return ok(data)


class ProfileView(APIView):
    permission_classes = [IsAuthenticated]
    permission_scope = "authenticated"

    @extend_schema(summary="当前登录用户信息", responses={200: dict})
    def get(self, request):
        from core.permissions import user_permission_values

        user = request.user

        perms = ["*:*:*"] if is_superadmin(user) else user_permission_values(user)
        return ok({
            "user": UserSerializer(user).data,
            "roles": user.role_keys(),
            "perms": perms,
        })

    @extend_schema(summary="修改个人资料", request=dict, responses={200: dict})
    def put(self, request):
        allowed = {"name", "nickname", "mobile", "email", "avatar", "gender"}
        avatar = request.data.get("avatar")
        if avatar is not None:
            # 只接受 data:image 内嵌图或 http(s) 链接，且限制长度——
            # avatar 最终渲染进 <img src>，放任意字符串等于开放脚本注入位
            text = str(avatar)
            if text and not (text.startswith("data:image/") or text.startswith(("http://", "https://"))):
                raise BizError("头像只支持图片链接或内嵌图片")
            if len(text) > 300_000:
                raise BizError("头像图片过大（超过约 220KB），请压缩后再上传")
        for key, value in request.data.items():
            if key in allowed:
                setattr(request.user, key, value)
        request.user.save()
        return ok(UserSerializer(request.user).data, msg="资料已更新")


class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticated]
    permission_scope = "authenticated"

    @extend_schema(summary="修改自己的密码", request=dict, responses={200: dict})
    def post(self, request):
        old = request.data.get("old_password") or ""
        new = request.data.get("new_password") or ""
        if not request.user.check_password(old):
            raise BizError("原密码不正确")
        from core.passwords import validate_password_strength

        validate_password_strength(new, request.user.username)
        if old == new:
            raise BizError("新密码不能与原密码相同")
        request.user.set_password(new)
        request.user.save(update_fields=["password"])
        cache.delete(SINGLE_KEY.format(request.user.pk))
        return ok(msg="密码已修改，请重新登录")


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]
    permission_scope = "authenticated"

    @extend_schema(summary="退出登录", request=None, responses={200: dict})
    def post(self, request):
        cache.delete(SINGLE_KEY.format(request.user.pk))
        return ok(msg="已退出登录")
