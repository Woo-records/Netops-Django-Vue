"""账号管理：检索 GZ OU 的域账号 + 快捷重置密码/解锁。

对应原项目 app_aduser_mgt：
- sync_user_info：从指定 OU 拉取账号存入本地（当前口径为总部 OU=GZ），已抽到
  plugins/aduser_mgt/sync.py，供页面按钮与每 6 小时的定时任务共用；
- reset_user_password：按账号组织(DN)重置域密码；
- unlock：清零 lockoutTime 解锁被锁定的账号。

支持「随机密码」（后端生成）与「手动输入」两种方式；
重置后明文密码只在响应里返回一次，不落库；
OU 通过 .env 的 AD_ACCOUNT_OU 配置，不硬编码。
"""
import secrets
import string

from django.conf import settings
from django.utils import timezone

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action

from core.exceptions import BizError
from core.ldap_sync import reset_password, unlock_account
from core.oplog import write_operation_log
from core.registry import register
from core.response import ok
from core.viewsets import ResourceViewSet
from plugins.aduser_mgt.models import AdMailConfig, AdUserMgt


def generate_password(length=8):
    """随机密码：大小写字母 + 数字 + 符号，保证复杂度。"""
    alphabet = string.ascii_letters + string.digits + "!@#$%"
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.isupper() for c in pwd) and any(c.islower() for c in pwd)
                and any(c.isdigit() for c in pwd) and any(c in "!@#$%" for c in pwd)):
            return pwd


class AdUserMgtSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdUserMgt
        fields = "__all__"


class AdMailConfigSerializer(serializers.ModelSerializer):
    """配置读取：授权码永远返回 ******，不把密码送到浏览器。"""

    smtp_password = serializers.SerializerMethodField()
    sent_today = serializers.SerializerMethodField()

    class Meta:
        model = AdMailConfig
        fields = "__all__"

    def get_smtp_password(self, obj):
        return "******" if obj.smtp_password else ""

    def get_sent_today(self, obj):
        from plugins.aduser_mgt import mailer

        return mailer.sent_today()


@register(key="aduser_mgt", name="账号管理", model=AdUserMgt, group="账号管理",
          icon="User", order=1)
class AdUserMgtViewSet(ResourceViewSet):
    """账号管理：面向「供应商/合作伙伴」OU 的账号检索与密码重置。"""

    queryset = AdUserMgt.objects.all()

    required_fields = ('account',)
    serializer_class = AdUserMgtSerializer
    filterset_fields = ["partner", "account_status"]
    # 顶部搜索框的关键词在这里逐字段 icontains 匹配（不区分大小写），
    # 由 DRF SearchFilter 在数据库层完成，因此覆盖分页之外的全部数据。
    search_fields = ["account", "username", "partner", "mobile", "email",
                     "account_vpn_group", "haiwai_vpn", "org_path",
                     "account_organization", "account_description"]
    ordering_fields = ["id", "partner", "account", "last_logon", "lockout_time", "sync_time",
                       "created_time", "pwd_expire_days", "update_datetime"]
    excel_fields = ("partner", "username", "mobile", "account", "org_path", "haiwai_vpn",
                    "account_organization", "account_status", "lockout_time", "last_logon",
                    "sync_time", "created_time", "pwd_expire_days")
    excel_filename = "账号管理.xlsx"

    @extend_schema(summary="从域控同步 GZ OU 账号", responses={200: dict})
    @action(methods=["get"], detail=False)
    def sync(self, request):
        """手动触发同步；定时任务（每 6 小时）自动执行同一逻辑。"""
        from plugins.aduser_mgt.sync import sync_gz_accounts

        result = sync_gz_accounts()
        message = (f"从域控同步账号：新增 {result['created']}，更新 {result['updated']}，"
                   f"移除过期 {result['removed']}（OU={result['ou']}）")
        write_operation_log(request, module="账号管理", message=message)
        return ok(result, msg=message)

    @extend_schema(summary="快捷重置密码（支持随机/手动）", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def reset_password(self, request):
        account = (request.data.get("account") or "").strip()
        obj = AdUserMgt.objects.filter(account=account).first()
        if not obj:
            # 兼容按 id 传（从列表行直接触发时可能带 id）
            pk = request.data.get("id")
            obj = AdUserMgt.objects.filter(pk=pk).first() if pk else None
        if not obj:
            raise BizError("未找到该账号，请先同步")

        mode = (request.data.get("mode") or "manual").strip()
        if mode not in ("manual", "random"):
            raise BizError("mode 只能是 manual（手动）或 random（随机）")

        if mode == "random":
            new_password = generate_password()
        else:
            new_password = (request.data.get("password") or "").strip()
            if len(new_password) < 8:
                raise BizError("手动密码至少 8 位")

        dn = obj.account_organization
        if not dn:
            raise BizError("该账号缺少组织架构(DN)，请先执行同步")
        reset_password(dn, new_password)

        obj.account_description = "密码已重置，可直接登录"
        update_fields = ["account_description", "update_datetime"]
        # 重置时域控会顺带解锁，本地锁定时间也要清掉，避免列表还显示旧的锁定时间
        obj.lockout_time = None
        update_fields.append("lockout_time")
        # 重置会顺带解锁（见 core.ldap_sync.reset_password），本地状态同步修正，
        # 不必等下一轮 6 小时同步，否则列表还显示「锁定」会让人以为没生效
        if obj.account_status == "锁定":
            obj.account_status = "启用"
            update_fields.append("account_status")
        # 刚改过密码，剩余天数直接按域策略给满，下一次同步会校正为精确值；
        # 密码永不过期的账号（9999）保持原样
        if obj.pwd_expire_days != 9999:
            obj.pwd_expire_days = settings.AD_PASSWORD_MAX_AGE_DAYS
            update_fields.append("pwd_expire_days")
        obj.save(update_fields=update_fields)
        # 只在响应里返回一次明文密码，便于复制给用户；不落库
        write_operation_log(
            request, module="账号管理",
            message=f"重置域账号密码：{obj.account}（{'随机' if mode == 'random' else '手动'}8位，已解锁）")
        return ok({"account": obj.account, "password": new_password},
                  msg=f"「{obj.account}」密码已重置（8 位），请复制新密码告知用户")

    @extend_schema(summary="解锁被锁定的域账号（支持批量）", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def unlock(self, request):
        """清零 lockoutTime 立即解锁，支持勾选多条一次处理。

        行内/顶部按钮都可能触发：account、id、ids（勾选行）任传其一；
        单台失败不影响其它账号，结果里返回失败明细。
        """
        keys = []
        account = (request.data.get("account") or "").strip()
        if account:
            keys.append(("account", account))
        pk = request.data.get("id")
        if pk:
            keys.append(("pk", pk))
        for value in (request.data.get("ids") or []):
            value = str(value).strip()
            if value:
                keys.append(("pk", value))

        objects, seen = [], set()
        for field, value in keys:
            obj = AdUserMgt.objects.filter(**{field: value}).first()
            if obj and obj.pk not in seen:
                objects.append(obj)
                seen.add(obj.pk)
        if not objects:
            raise BizError("未找到该账号，请先同步")

        done, failed = [], []
        for obj in objects:
            dn = obj.account_organization
            if not dn:
                failed.append(f"{obj.account}: 缺少组织架构(DN)")
                continue
            try:
                unlock_account(dn)
            except Exception as exc:  # noqa: BLE001  单台失败不中断批量
                failed.append(f"{obj.account}: {str(exc)[:100]}")
                continue
            obj.account_status = "启用"
            obj.lockout_time = None
            obj.save(update_fields=["account_status", "lockout_time", "update_datetime"])
            done.append(obj.account)

        msg = f"已解锁 {len(done)}/{len(objects)} 个账号"
        detail = ""
        if failed:
            detail = "；".join(failed)
            msg += "；失败：" + "；".join(failed[:3])
        write_operation_log(request, module="账号管理",
                            message=f"解锁域账号：{', '.join(done[:10]) or '-'}（{len(done)}/{len(objects)}）",
                            detail=detail, status_code=200 if done else 400)
        return ok({"total": len(objects), "success": len(done), "failed": failed}, msg=msg)

    # ---------------- 密码到期邮件提醒（页面可配，不写死） ----------------
    @extend_schema(summary="查看密码到期邮件提醒配置", responses={200: dict})
    @action(methods=["get"], detail=False)
    def mail_config(self, request):
        return ok(AdMailConfigSerializer(AdMailConfig.load()).data)

    @extend_schema(summary="保存密码到期邮件提醒配置", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def set_mail_config(self, request):
        """保存配置；保存后下一分钟的滴答即按新配置判断，不需要重启服务。"""
        import re

        cfg = AdMailConfig.load()
        data = request.data
        bool_fields = ("enabled", "smtp_use_ssl", "skip_never_expire", "only_enabled")
        for key in bool_fields:
            if key in data:
                setattr(cfg, key, bool(data.get(key)))
        str_fields = ("subject", "portal_url", "backup_url", "guide_url",
                      "smtp_host", "smtp_user", "sender_name", "test_email")
        for key in str_fields:
            if key in data:
                setattr(cfg, key, str(data.get(key) or "").strip() or None)

        if "send_time" in data:
            value = str(data.get("send_time") or "").strip()
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
                raise BizError("发送时间格式应为 HH:MM，例如 16:00")
            cfg.send_time = value
        if "days_ladder" in data:
            raw = str(data.get("days_ladder") or "").replace("，", ",")
            days = sorted({int(p) for p in raw.split(",") if p.strip().isdigit()})
            if not days:
                raise BizError("提醒档位至少要填一个天数，例如 1,3,7,15")
            if max(days) > 365:
                raise BizError("提醒档位最大 365 天")
            cfg.days_ladder = ",".join(str(d) for d in days)
        if "smtp_port" in data:
            try:
                port = int(data.get("smtp_port") or 587)
            except (TypeError, ValueError):
                port = 587
            cfg.smtp_port = max(1, min(port, 65535))
        # 授权码留空或掩码 = 不修改
        pwd = str(data.get("smtp_password") or "")
        if pwd and pwd != "******":
            # P2-10：授权码加密后落库，DB / dump 里不再有明文
            from core.crypto import encrypt
            cfg.smtp_password = encrypt(pwd.strip())
        if cfg.test_email and "@" not in cfg.test_email:
            raise BizError("测试收件邮箱格式不正确")
        cfg.save()
        write_operation_log(
            request, module="账号管理",
            message=(f"保存密码到期邮件提醒：{'开' if cfg.enabled else '关'}，"
                     f"每天 {cfg.send_time}，档位 {cfg.days_ladder} 天"))
        return ok(AdMailConfigSerializer(cfg).data, msg="邮件提醒配置已保存")

    @extend_schema(summary="预览今天该提醒的账号", responses={200: dict})
    @action(methods=["get"], detail=False)
    def mail_preview(self, request):
        """按当前配置计算名单，不发信。页面用来先看「今天会发给谁」。"""
        from plugins.aduser_mgt import mailer

        cfg = AdMailConfig.load()
        rows = mailer.candidates(cfg)
        return ok({
            "count": len(rows),
            "items": [{"account": a, "username": n, "email": e, "days": d}
                      for a, n, e, d in rows],
            "ladder": cfg.ladder(),
            "sent_today": mailer.sent_today(),
        })

    @extend_schema(summary="发送测试邮件", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def mail_test(self, request):
        """只发给页面上填的测试邮箱，不会打扰真实账号。"""
        from plugins.aduser_mgt import mailer

        cfg = AdMailConfig.load()
        to_addr = str(request.data.get("to") or cfg.test_email or "").strip()
        try:
            days = int(request.data.get("days") or 3)
        except (TypeError, ValueError):
            days = 3
        try:
            message = mailer.send_test(cfg, to_addr, days=max(1, min(days, 30)))
        except Exception as exc:  # noqa: BLE001  把 SMTP 的真实原因抛回页面
            write_operation_log(request, module="账号管理",
                                message=f"密码到期提醒测试发送失败：{str(exc)[:150]}", status_code=400)
            raise BizError(f"测试邮件发送失败：{exc}") from exc
        write_operation_log(request, module="账号管理",
                            message=f"密码到期提醒测试邮件：{to_addr}")
        return ok({"to": to_addr}, msg=message)

    @extend_schema(summary="立即按配置发送一轮提醒", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def mail_send(self, request):
        """手工补发（定时任务每天只发一轮）；不会重复发已发过的当天名单之外的东西。"""
        from plugins.aduser_mgt import mailer

        cfg = AdMailConfig.load()
        result = mailer.send_round(cfg)
        cfg.last_run_at = timezone.now()
        cfg.last_result = mailer.summary_text(result)
        cfg.save(update_fields=["last_run_at", "last_result"])
        if result.get("sent"):
            mailer.mark_sent_today()
        write_operation_log(
            request, module="账号管理",
            message=f"手工发送密码到期提醒：{mailer.summary_text(result)}",
            status_code=200 if not result.get("failed") else 400)
        if result.get("failed") and not result.get("sent"):
            raise BizError(mailer.summary_text(result))
        return ok(result, msg=mailer.summary_text(result))
