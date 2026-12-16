"""域账号同步核心逻辑。

api.sync（手动按钮）与定时任务（每 6 小时）共用这一个函数，保证口径一致。
"""
import datetime as _dt
import re
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone as tz

from core.ldap_sync import ad_timestamp_to_date, fetch_entries, password_active_days
from plugins.aduser_mgt.models import AdUserMgt


def supplier_ou():
    """账号管理检索的 OU（内部员工），优先取配置 AD_ACCOUNT_OU。"""
    return getattr(settings, "AD_ACCOUNT_OU", "") or ""


def _vpn_group(member_of):
    """从 memberOf 里提取 VPN 组名（CN=xxx,OU=...,OU=<供应商分支>）。"""
    supplier = getattr(settings, "AD_SUPPLIER_OU", "") or ""
    branch = re.search(r"OU=([^,]+)", supplier)
    pattern = (r"CN=([^,]+),OU=[^,]+,OU=" + re.escape(branch.group(1))
               if branch else r"CN=([^,]+)")
    match = re.search(pattern, str(member_of))
    return match.group(1) if match else ""


def _haiwai_vpn(member_of):
    """海外VPN开通判断：memberOf 里 CN 含配置关键字的安全组。

    返回组名（多个逗号分隔），空串=未开通。
    """
    keyword = (getattr(settings, "AD_OVERSEAS_GROUP_KEYWORD", "") or "vpn").lower()
    groups = re.findall(r"CN=([^,]+)", str(member_of) or "")
    hit = [g.strip() for g in groups if keyword in g.lower()]
    return ", ".join(dict.fromkeys(hit))  # 去重保序


def _org_path(dn):
    """DN → 组织架构 OU 链（顶层在前），如 总部/事业部/渠道部。"""
    ous = [seg[3:] for seg in str(dn or "").split(",") if seg.upper().startswith("OU=")]
    return "/".join(reversed(ous))


def _last_logon(value):
    """AD lastLogonTimestamp → 本地 naive datetime；从未登录/缺失返回 None。"""
    if isinstance(value, _dt.datetime):
        changed = value
    else:
        changed = ad_timestamp_to_date(value)
    if not changed or changed.year < 2000:  # 0 / 1601 年表示从未登录
        return None
    # USE_TZ=False（库存本地时间）时落库统一 naive 本地时间
    if not settings.USE_TZ:
        return tz.make_naive(changed) if not tz.is_naive(changed) else changed
    return tz.make_aware(changed, None) if tz.is_naive(changed) else changed


def _created_time(value):
    """AD whenCreated → 本地时间：账号在域控里真正的创建时间。

    和 sync_time 完全是两回事：sync_time 是这份快照什么时候从域控拉回来的，
    账号早就在域里了。取不到就返回 None（页面显示空），绝不拿 sync_time 顶替。

    whenCreated 可能被 ldap3 转成 datetime（get_info=ALL 时），也可能是
    广义时间字符串 20230115093000.0Z 或 18 位文件时间，三种都兼容。
    这些值都是 UTC，落库前换成 settings.TIME_ZONE 的本地时间。
    """
    if not value:
        return None
    if isinstance(value, _dt.datetime):
        created = value
    else:
        text = str(value).strip()
        if text.isdigit():
            created = ad_timestamp_to_date(text)
        else:
            match = re.match(r"^(\d{14})(?:\.\d+)?Z?$", text)
            if not match:
                return None
            try:
                created = _dt.datetime.strptime(match.group(1), "%Y%m%d%H%M%S")
            except ValueError:
                return None
    if not created or created.year <= 1601:
        return None
    local_tz = ZoneInfo(settings.TIME_ZONE or "Asia/Shanghai")
    if tz.is_naive(created):
        created = created.replace(tzinfo=ZoneInfo("UTC"))
    created = created.astimezone(local_tz).replace(tzinfo=None)
    return tz.make_aware(created, None) if settings.USE_TZ else created


def _lockout_time(value):
    """AD lockoutTime → 本地时间；未锁定（0 / 1601）返回 None。"""
    if isinstance(value, _dt.datetime):
        changed = value
    else:
        changed = ad_timestamp_to_date(value)
    if not changed or changed.year <= 1601:
        return None
    if not settings.USE_TZ:
        return tz.make_naive(changed) if not tz.is_naive(changed) else changed
    return tz.make_aware(changed, None) if tz.is_naive(changed) else changed


def _never_expire(uac):
    """userAccountControl 含 DONT_EXPIRE_PASSWORD（65536）= 密码永不过期。"""
    try:
        return bool(int(str(uac)) & 65536)
    except (TypeError, ValueError):
        return False


def _is_locked(value):
    """lockoutTime 非零即处于锁定状态。

    ldap3 在 get_info=ALL 时可能自动把 lockoutTime 转成 datetime（1601=未锁定），
    也可能是 18 位文件时间字符串，两种都要兼容。
    """
    if isinstance(value, _dt.datetime):
        return value.year > 1601
    if value is None:
        return False
    text = str(value)
    return text.isdigit() and int(text) > 0


def sync_gz_accounts():
    """检索 GZ OU（总部员工）下的用户，覆盖写入本地快照。

    返回 {created, updated, removed}。
    """
    base = supplier_ou()
    # 直接在 GZ OU 子树下搜索，避免全域搜索浪费；分页由 fetch_entries 处理
    entries = fetch_entries("(objectClass=user)", attributes=[
        "cn", "sAMAccountName", "distinguishedName", "userAccountControl",
        "accountExpires", "description", "mobile", "mail", "memberOf",
        "lastLogonTimestamp", "pwdLastSet", "lockoutTime", "whenCreated",
    ], search_base=base)

    ou_key = base.split(",")[0]           # OU=GZ
    rows = [e for e in entries if ou_key in (e.get("distinguishedName") or "")]

    existing = {u.account: u for u in AdUserMgt.objects.all()}
    create, update = [], []
    for entry in rows:
        account = entry.get("sAMAccountName")
        if not account:
            continue
        dn = entry.get("distinguishedName") or ""
        uac = entry.get("userAccountControl") or ""
        # 状态优先级：禁用 > 锁定 > 启用（锁定=账号启用但连续输错密码被 AD 锁住）
        if str(uac) in ("512", "66048"):
            status = "锁定" if _is_locked(entry.get("lockoutTime")) else "启用"
        else:
            status = "禁用"
        # 归属部门 = GZ 下直接子 OU（DN 里紧挨 OU=GZ 前面的一段）。
        # 如 CN=张三,OU=代理商渠道,OU=线下渠道,OU=大众及功效护肤事业部,OU=GZ → 大众及功效护肤事业部；
        # 直接挂在 GZ 根下（前一段不是 OU）则回退「GZ」。
        partner = "GZ"
        segs = dn.split(",")
        for i, seg in enumerate(segs):
            if seg.startswith("OU=") and seg[3:].upper() == "GZ":
                if i > 0 and segs[i - 1].startswith("OU="):
                    partner = segs[i - 1][3:]
                break
        payload = {
            "username": entry.get("cn") or account,
            "mobile": entry.get("mobile") or "",
            "email": entry.get("mail") or "",
            "account_organization": dn,
            "account_control": str(uac),
            "account_status": status,
            "account_expires": str(entry.get("accountExpires") or ""),
            "account_vpn_group": _vpn_group(entry.get("memberOf") or ""),
            "haiwai_vpn": _haiwai_vpn(entry.get("memberOf") or ""),
            "org_path": _org_path(dn),
            "account_description": entry.get("description") or "",
            "partner": partner,
            "last_logon": _last_logon(entry.get("lastLogonTimestamp")),
            "lockout_time": _lockout_time(entry.get("lockoutTime")),
            # 每次同步都写入，列表里可判断这份快照是什么时候从域控取的
            "sync_time": tz.now(),
            # 账号在域控里的真实创建时间（whenCreated），取不到留空
            "created_time": _created_time(entry.get("whenCreated")),
            # 密码设为「永不过期」（userAccountControl 第 16 位 DONT_EXPIRE_PASSWORD）
            # 的账号统一返回 9999，前端显示「永不过期」
            "pwd_expire_days": 9999 if _never_expire(uac) else password_active_days(entry.get("pwdLastSet")),
        }
        obj = existing.get(account)
        if obj:
            for key, value in payload.items():
                setattr(obj, key, value)
            update.append(obj)
        else:
            create.append(AdUserMgt(account=account, **payload))

    if create:
        AdUserMgt.objects.bulk_create(create, batch_size=500, ignore_conflicts=True)
    if update:
        AdUserMgt.objects.bulk_update(
            update, ["username", "mobile", "email", "account_organization", "account_control",
                     "account_status", "account_expires", "account_vpn_group",
                     "haiwai_vpn", "org_path",
                     "account_description", "partner", "last_logon", "lockout_time",
                     "sync_time", "created_time", "pwd_expire_days", "update_datetime"],
            batch_size=500)
    # 清理不在当前 OU 范围内的旧快照（如早期同步过的其他分支账号）
    stale_ids = [u.id for u in existing.values()
                 if ou_key not in (u.account_organization or "")]
    if stale_ids:
        AdUserMgt.objects.filter(id__in=stale_ids).delete()
    return {"created": len(create), "updated": len(update), "removed": len(stale_ids),
            "ou": ou_key}
