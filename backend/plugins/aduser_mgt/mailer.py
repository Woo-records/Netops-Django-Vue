"""AD 账号密码到期邮件提醒。

每天按配置时间，对密码剩余天数命中档位的账号发送提醒邮件。
时间 / 档位 / 标题 / 正文链接 / SMTP 全部存库，页面可改；测试邮件地址也在页面上填。
"""
import datetime as _dt
import logging
import smtplib
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

from django.conf import settings
from django.core.cache import cache

from plugins.aduser_mgt.models import AdMailConfig, AdUserMgt

logger = logging.getLogger(__name__)

# 每天只发一轮的标记：{日期}，避免每分钟的滴答重复发送
SENT_DATE_KEY = "ad_mail_sent_date"


# ---------------------------------------------------------------- 名单
def candidates(cfg=None):
    """今天该提醒的账号：剩余天数命中档位 + 有邮箱 + 状态合适。

    返回 [(账号, 姓名, 邮箱, 剩余天数)]，按剩余天数升序。
    """
    cfg = cfg or AdMailConfig.load()
    ladder = cfg.ladder()
    qs = AdUserMgt.objects.filter(pwd_expire_days__in=ladder)
    qs = qs.exclude(email__isnull=True).exclude(email="")
    if cfg.skip_never_expire:
        qs = qs.exclude(pwd_expire_days=9999)
    if cfg.only_enabled:
        qs = qs.filter(account_status="启用")
    rows = []
    for obj in qs.order_by("pwd_expire_days", "account"):
        email = (obj.email or "").strip()
        if "@" not in email:
            continue
        rows.append((obj.account or "", obj.username or obj.account or "",
                     email, obj.pwd_expire_days))
    return rows


# ---------------------------------------------------------------- 正文
def render_body(account, days, cfg=None, name=""):
    """按老平台版式渲染 HTML 正文；链接与文案取页面配置，缺省回落到默认值。"""
    cfg = cfg or AdMailConfig.load()
    # 取值为：页面配置 > settings.AD_MAIL_*_URL（.env）> 空。
    # 三者都空时不渲染链接，避免发出一封 href="" 的死链邮件。
    portal = ((cfg.portal_url or "").strip()
              or getattr(settings, "AD_MAIL_PORTAL_URL", "") or "")
    backup = ((cfg.backup_url or "").strip()
              or getattr(settings, "AD_MAIL_BACKUP_URL", "") or "")
    guide = ((cfg.guide_url or "").strip()
             or getattr(settings, "AD_MAIL_GUIDE_URL", "") or "")
    domain = getattr(settings, "LDAP_DOMAIN", "") or "DOMAIN"
    portal_line = (f'<a href="{portal}" style="color: #0056b3;">{portal}</a>'
                   if portal else "（改密地址未配置，请联系 IT 服务台）")
    backup_line = (f'<a href="{backup}" style="color: #0056b3;">{backup}</a>'
                   if backup else "（备用改密地址未配置，请联系 IT 服务台）")
    guide_line = (
        f'<p><b>| 修改步骤</b> <a href="{guide}" style="color: #0056b3;">'
        "Windows系统修改个人域账号密码</a></p>" if guide else "")
    return f"""
    <html>
    <body style="font-family: 'Microsoft YaHei', sans-serif; line-height: 1.6;">
        <div style="border-bottom: 2px solid #333; padding-bottom: 5px; font-weight: bold;">
            ⚠️ 密码即将过期提醒
        </div>
        <p>您的账号 <span style="color: #0056b3; font-weight: bold;">{account}</span>
        （域账号 / 电脑账号）密码将在 <b>{days}</b> 天后过期。</p>
        <p>请及时修改，否则将影响：<b>电脑登录 / WIFI / 共享网盘 / aTrust VPN</b></p>

        <p><b>【修改密码】</b></p>

        <p><b>| 推荐方式（公司内网）</b><br>
        {portal_line}
        （支持校验历史密码/邮箱验证找回进行修改密码）<br>
        填写：用户名（{account}）+ 旧密码 + 新密码</p>

        <p><b>| 备用方式（公司内网）</b><br>
        {backup_line}<br>
        填写：域\\用户名（{domain}\\{account}）+ 旧密码 + 新密码</p>

        {guide_line}

        <p><b>【温馨提示】：</b></p>
        <ol>
            <li><b>密码要求：</b>长度至少8位，需包含大写字母、小写字母、数字、特殊符号（4选3）。</li>
            <li><b>必须更新：</b>修改后，请使用新密码重新登录 <b>电脑、WIFI、网盘及 aTrust VPN</b>。</li>
            <li><b>其他问题：</b>如密码无法修改、修改后无法连接，请参考上述修改步骤底部常见问题或者联系 IT 小哥处理。</li>
        </ol>

        <hr style="border: none; border-top: 1px solid #ccc;">
    </body>
    </html>
    """


# ---------------------------------------------------------------- 发送
def _connection(cfg):
    """按配置建 SMTP 连接：465 用 SSL，其它端口用 STARTTLS。"""
    # P2-10：库里存的是密文，登录前先解密（历史明文行 decrypt 会原样返回）
    from core.crypto import decrypt
    _pwd = decrypt(cfg.smtp_password)
    if not (cfg.smtp_host and cfg.smtp_user and _pwd):
        raise ValueError("邮件服务器/发件账号/授权码未配置")
    port = int(cfg.smtp_port or (465 if cfg.smtp_use_ssl else 587))
    if cfg.smtp_use_ssl:
        server = smtplib.SMTP_SSL(cfg.smtp_host, port, timeout=15)
    else:
        server = smtplib.SMTP(cfg.smtp_host, port, timeout=15)
        server.starttls()
    server.login(cfg.smtp_user, _pwd)
    return server


def _send(server, cfg, to_addr, subject, html):
    msg = MIMEText(html, "html", "utf-8")
    sender = cfg.smtp_user
    display = (cfg.sender_name or "").strip()
    msg["From"] = (formataddr((str(Header(display, "utf-8")), sender))
                   if display else sender)
    msg["To"] = to_addr
    msg["Subject"] = Header(subject, "utf-8")
    server.sendmail(sender, [to_addr], msg.as_string())


def send_test(cfg, to_addr, days=3):
    """发一封样稿给指定邮箱（账号名用 demo 账号，避免泄露真实账号）。"""
    to_addr = (to_addr or "").strip()
    if "@" not in to_addr:
        raise ValueError("请填写有效的测试收件邮箱")
    server = _connection(cfg)
    try:
        subject = (cfg.subject or "⚠️域账号/电脑账号密码过期提醒").strip()
        html = render_body("demo.account", days, cfg, "测试账号")
        # 标题加前缀，避免和真实提醒混淆
        _send(server, cfg, to_addr, f"[测试] {subject}", html)
    finally:
        try:
            server.quit()
        except Exception:  # noqa: BLE001  已发完，关闭失败不影响结果
            pass
    return f"测试邮件已发送至 {to_addr}"


def send_round(cfg=None, dry_run=False):
    """跑一轮：给所有命中档位的账号发提醒。

    返回 {sent, failed, total, errors}；dry_run=True 只算名单不发信。
    """
    cfg = cfg or AdMailConfig.load()
    rows = candidates(cfg)
    if dry_run:
        return {"total": len(rows), "sent": 0, "failed": 0,
                "accounts": [{"account": a, "name": n, "email": e, "days": d}
                             for a, n, e, d in rows]}
    result = {"total": len(rows), "sent": 0, "failed": 0, "errors": []}
    if not rows:
        return result
    subject = (cfg.subject or "⚠️域账号/电脑账号密码过期提醒").strip()
    try:
        server = _connection(cfg)
    except Exception as exc:  # noqa: BLE001
        result["failed"] = len(rows)
        result["errors"].append(f"连接邮件服务器失败：{exc}")
        return result
    try:
        for account, name, email, days in rows:
            try:
                _send(server, cfg, email, subject, render_body(account, days, cfg, name))
                result["sent"] += 1
            except Exception as exc:  # noqa: BLE001  单个失败不中断整轮
                result["failed"] += 1
                if len(result["errors"]) < 10:
                    result["errors"].append(f"{account}: {str(exc)[:120]}")
    finally:
        try:
            server.quit()
        except Exception:  # noqa: BLE001
            pass
    return result


def summary_text(result):
    """把结果拼成一句话，写进配置页的「上次执行结果」。"""
    base = f"共 {result.get('total', 0)} 个账号，成功 {result.get('sent', 0)}，失败 {result.get('failed', 0)}"
    errors = result.get("errors") or []
    return base + ("；" + "；".join(errors[:3]) if errors else "")


def mark_sent_today():
    # 项目统一 USE_TZ=False（库里存本地时间），这里直接用本地日期即可，
    # 不要用 timezone.localdate()——那种写法在 naive datetime 下会抛 ValueError
    cache.set(SENT_DATE_KEY, _dt.date.today().isoformat(), 3 * 86400)


def sent_today():
    return cache.get(SENT_DATE_KEY) == _dt.date.today().isoformat()
