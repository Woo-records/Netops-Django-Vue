"""AD / LDAP 同步适配层。

原项目在 ad_user、aduser_mgt、haiwai、supplier 四个模块里各自实现了一遍
ldap 连接 + 字段映射 + 密码有效期计算，且把域控地址硬编码在代码里。
这里收敛成一个函数，账号模块只负责"字段怎么映射"。
"""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from core.exceptions import BizError

_logger = logging.getLogger(__name__)

# 典型的 AD 时间戳：100 纳秒为单位，从 1601-01-01 起算
AD_EPOCH = datetime(1601, 1, 1)
FILETIME_PER_DAY = 864_000_000_000
# pwd_expire_days 的哨兵值：9999=密码永不过期，-9999=下次登录必须改密
PWD_NEVER_EXPIRE = 9999
PWD_MUST_CHANGE = -9999


def is_configured():
    return all([settings.LDAP_SERVER, settings.LDAP_BIND_DN, settings.LDAP_BIND_PASSWORD])


def make_server():
    """根据 LDAP_SERVER 构造 Server 对象。

    支持 ldaps://host（636 + SSL）、ldap://host（389）、纯主机名（按 SSL 处理，
    AD 改密要求 LDAPS/StartTLS，纯 389 无法重置密码）。
    域控普遍是自签证书，跳过证书校验。
    """
    import ssl

    from ldap3 import Tls

    url = (settings.LDAP_SERVER or "").strip()
    if url.startswith("ldaps://"):
        host, use_ssl = url[len("ldaps://"):].rstrip("/"), True
    elif url.startswith("ldap://"):
        host, use_ssl = url[len("ldap://"):].rstrip("/"), False
    else:
        host, use_ssl = url.rstrip("/"), True

    kwargs = {"get_info": "ALL", "use_ssl": use_ssl,
              "port": 636 if use_ssl else 389}
    if use_ssl:
        kwargs["tls"] = Tls(validate=ssl.CERT_NONE)
    from ldap3 import Server
    return Server(host, **kwargs)


def make_connection():
    from ldap3 import Connection
    return Connection(make_server(), user=settings.LDAP_BIND_DN,
                      password=settings.LDAP_BIND_PASSWORD,
                      auto_bind=True, receive_timeout=30)


def ad_timestamp_to_date(value):
    """AD 的 pwdLastSet / whenCreated 是 18 位整数文件时间。"""
    if not value or not str(value).isdigit():
        return None
    try:
        return AD_EPOCH + timedelta(microseconds=int(value) // 10)
    except (OverflowError, ValueError):
        return None


def password_active_days(pwd_last_set):
    """按 AD 密码策略(AD_PASSWORD_MAX_AGE_DAYS)算剩余天数，负数=已过期。

    口径：**到期日 - 现在，向下取整到整天**。
    不能写成 `max_age - (now - changed).days`：那是先对已用天数取整再相减，
    会把「还剩 2 天 16 小时」算成 3 天，所有提醒都会比老平台早一天发出去。

    pwdLastSet 可能是 18 位文件时间字符串，也可能被 ldap3 schema 自动转成
    datetime 对象（get_info=ALL 时），两种都要兼容。两者都是 **UTC** 时间，
    而本项目库存本地时间（USE_TZ=False、timezone.now() 返回本地 naive），
    所以要先换成东八区再相减，否则每天 08:00-09:00（UTC 日界）前后，
    同一个账号的剩余天数会莫名跳一天。

    pwdLastSet=0（ldap3 转成 1601-01-01）= 管理员重置后「下次登录必须改密」，
    此时按 1601 年算会得到「已过期 15 万年」这种荒唐值，单独用 -9999 表示待改密。
    """
    import datetime as _dt

    if isinstance(pwd_last_set, _dt.datetime):
        changed = pwd_last_set
    else:
        changed = ad_timestamp_to_date(pwd_last_set)
    if not changed:
        return PWD_MUST_CHANGE
    if changed.year <= 1601:
        return PWD_MUST_CHANGE
    local_tz = ZoneInfo(settings.TIME_ZONE or "Asia/Shanghai")
    # AD 给的是 UTC：naive 的按 UTC 解释，aware 的直接换时区
    if timezone.is_naive(changed):
        changed = changed.replace(tzinfo=ZoneInfo("UTC"))
    changed = changed.astimezone(local_tz).replace(tzinfo=None)
    max_age = int(getattr(settings, "AD_PASSWORD_MAX_AGE_DAYS", 180))
    expire = changed + _dt.timedelta(days=max_age)
    now = timezone.now()
    if timezone.is_aware(now):
        now = now.astimezone(local_tz).replace(tzinfo=None)
    return (expire - now).days


def _norm_attr(value):
    """ldap3 原始响应里单值属性也是 list；单元素取首个，多值（如 memberOf）保留。"""
    if isinstance(value, list):
        return value[0] if len(value) == 1 else value
    return value


def fetch_entries(search_filter="(objectClass=user)", attributes=None, limit=5000,
                  search_base=None):
    """从域控拉取账号。

    AD 单次查询默认最多返回 1000 条（MaxPageSize），必须用 paged_search 分页。
    search_base 可指定起始 DN（如供应商 OU），默认搜全 LDAP_BASE_DN。
    """
    if not is_configured():
        raise BizError("未配置域控连接（LDAP_SERVER / LDAP_BIND_DN / LDAP_BIND_PASSWORD）")
    try:
        from ldap3 import SUBTREE
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    attributes = attributes or [
        "sAMAccountName", "cn", "mail", "mobile", "employeeNumber",
        "distinguishedName", "userAccountControl", "pwdLastSet", "whenCreated",
    ]
    conn = make_connection()
    try:
        results = conn.extend.standard.paged_search(
            search_base or settings.LDAP_BASE_DN, search_filter,
            search_scope=SUBTREE, attributes=attributes,
            paged_size=1000, size_limit=limit, generator=False)
        out = []
        for r in results:
            if not isinstance(r, dict) or r.get("type") != "searchResEntry":
                continue
            row = {k: _norm_attr(v) for k, v in r["attributes"].items()}
            row["dn"] = r["dn"]
            out.append(row)
        return out
    finally:
        conn.unbind()


def find_user(account, attributes=None):
    """按 sAMAccountName 精确查找单个域账号（全域一次查询，不走分页）。

    返回归一化后的属性字典（含 dn），找不到返回 None。
    """
    if not is_configured():
        raise BizError("未配置域控连接（LDAP_SERVER / LDAP_BIND_DN / LDAP_BIND_PASSWORD）")
    try:
        from ldap3 import SUBTREE
        from ldap3.utils.conv import escape_filter_chars
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    attributes = attributes or ["sAMAccountName", "cn", "mail", "distinguishedName", "memberOf"]
    conn = make_connection()
    try:
        filt = f"(sAMAccountName={escape_filter_chars(str(account).strip())})"
        conn.search(settings.LDAP_BASE_DN, filt, search_scope=SUBTREE,
                    attributes=attributes, size_limit=5)
        if not conn.entries:
            return None
        row = {k: _norm_attr(v) for k, v in conn.entries[0].entry_attributes_as_dict.items()}
        row["dn"] = conn.entries[0].entry_dn
        return row
    finally:
        conn.unbind()


def _expire_filetime(expire):
    """到期日 → AD accountExpires 文件时间字符串；None 表示永不过期（写 0）。"""
    if not expire:
        return "0"
    days = (datetime.combine(expire, datetime.min.time()) - AD_EPOCH).days
    return str(days * FILETIME_PER_DAY)


def create_user(ou_dn, account, display_name, password, mobile=None, expire=None):
    """在指定 OU 下创建域账号并启用。"""
    if not is_configured():
        raise BizError("未配置域控连接，无法创建域账号")
    try:
        from ldap3 import ALL, MODIFY_REPLACE, Connection, Server
        from ldap3.extend.microsoft.modifyPassword import ad_modify_password
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    conn = make_connection()
    dn = f"CN={display_name},{ou_dn}"
    attributes = {
        "objectClass": ["top", "person", "organizationalPerson", "user"],
        "sAMAccountName": account,
        "userPrincipalName": f"{account}@{settings.LDAP_DOMAIN}" if settings.LDAP_DOMAIN else account,
        "displayName": display_name,
        "userAccountControl": 514,  # 先禁用，设完密码再启用
    }
    if mobile:
        attributes["mobile"] = mobile
    try:
        if not conn.add(dn, attributes=attributes):
            raise BizError(f"创建失败：{conn.result.get('message', '未知原因')}")
        ad_modify_password(conn, dn, password, None)
        conn.modify(dn, {"userAccountControl": [(MODIFY_REPLACE, [512])]})
        if expire:
            conn.modify(dn, {"accountExpires": [(MODIFY_REPLACE, [_expire_filetime(expire)])]})
        return dn
    finally:
        conn.unbind()


def reuse_user(dn, password, expire=None, enable=True):
    """复用已存在的域账号：重置密码 + 解锁 + 到期日对齐（必要时启用）。

    供应商人员重新入职时，域里通常还留着上次的账号，直接新建会报
    ENTRY_EXISTS。这里按「当成本次新建的账号交付」处理：换新密码、清锁定、
    到期日与本次批量一致，否则对方可能拿到密码却因为账号已过期/被停用登不上。

    返回账号原本是否为禁用状态（已顺带启用时 True），便于上层如实告知。
    """
    if not is_configured():
        raise BizError("未配置域控连接，无法复用域账号")
    try:
        from ldap3 import MODIFY_REPLACE
        from ldap3.extend.microsoft.modifyPassword import ad_modify_password
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    conn = make_connection()
    try:
        if not ad_modify_password(conn, dn, password, None):
            raise BizError(f"密码重置失败：{conn.result.get('message', '未知原因')}")
        # pwdLastSet=-1：让 AD 按当前时间重置密码标记，新密码可直接登录不用再改
        if not conn.modify(dn, {
            "pwdLastSet": [(MODIFY_REPLACE, ["-1"])],
            "lockoutTime": [(MODIFY_REPLACE, ["0"])],
            "accountExpires": [(MODIFY_REPLACE, [_expire_filetime(expire)])],
        }):
            raise BizError(f"解锁/到期日同步失败：{conn.result.get('message', '未知原因')}")

        was_disabled = False
        if enable:
            conn.search(dn, "(objectClass=user)", attributes=["userAccountControl"])
            uac = 0
            if conn.entries:
                try:
                    uac = int(conn.entries[0].userAccountControl.value or 0)
                except (TypeError, ValueError):
                    uac = 0
            if uac & 2:  # ACCOUNTDISABLE
                was_disabled = True
                conn.modify(dn, {"userAccountControl": [(MODIFY_REPLACE, [str(uac & ~2)])]})
        return was_disabled
    finally:
        conn.unbind()


def reset_password(dn, new_password):
    """重置域账号密码。AD 要求 LDAPS(636) 或 StartTLS，未开启时给出明确提示。

    同时清 lockoutTime：域策略 lockoutDuration=0 时被锁账号不会自动恢复，
    只改密码不解锁，用户仍然登不上，现场很容易误判成「重置把账号锁了」。
    """
    if not is_configured():
        raise BizError("未配置域控连接，无法重置密码")
    try:
        from ldap3 import ALL, MODIFY_REPLACE, Connection, Server
        from ldap3.extend.microsoft.modifyPassword import ad_modify_password
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    conn = make_connection()
    try:
        if not ad_modify_password(conn, dn, new_password, None):
            raise BizError(f"域控拒绝修改：{conn.result.get('message', '未知原因')}")
        # 不要强制「下次登录改密码」：pwdLastSet=-1 让 AD 按当前时间重置标记，
        # 管理员重置完用户拿到的新密码就能直接登录，不用再改一次
        if not conn.modify(dn, {"pwdLastSet": [(MODIFY_REPLACE, ["-1"])]}):
            _logger.warning("pwdLastSet 置 -1 失败：%s %s", dn, conn.result.get("message"))
        # 顺手解锁：lockoutTime 清零，避免「改了密码还是登不上」
        if not conn.modify(dn, {"lockoutTime": [(MODIFY_REPLACE, ["0"])]}):
            _logger.warning("lockoutTime 清零失败：%s %s", dn, conn.result.get("message"))
        return True
    finally:
        conn.unbind()


def unlock_account(dn):
    """解锁被锁定的域账号（清零 lockoutTime）。

    连续输错密码达到阈值后 AD 会锁定账号，账号本身仍是启用状态，
    等锁定时间自然过期前，管理员可通过本函数立即解锁。
    """
    if not is_configured():
        raise BizError("未配置域控连接，无法解锁账号")
    try:
        from ldap3 import MODIFY_REPLACE
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    conn = make_connection()
    try:
        conn.modify(dn, {"lockoutTime": [(MODIFY_REPLACE, ["0"])]})
        if conn.result.get("result") != 0:
            raise BizError(f"解锁失败：{conn.result.get('message', '未知原因')}")
        return True
    finally:
        conn.unbind()


def add_user_to_group(user_dn, group_dn):
    """把用户加入指定的 AD 安全组（海外 VPN 组 / 供应商 VPN 组）。

    group_dn 形如 CN=VPN_Users,OU=Groups,DC=example,DC=com。
    已在该组时返回 False，不重复添加。
    """
    if not is_configured():
        raise BizError("未配置域控连接，无法修改用户组")
    try:
        from ldap3 import ALL, MODIFY_ADD, Connection, Server
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    conn = make_connection()
    try:
        # 先查用户当前 memberOf，避免重复加组报错
        conn.search(user_dn, "(objectClass=user)", attributes=["memberOf"])
        member_of = ""
        if conn.entries:
            member_of = str(conn.entries[0].memberOf or "")
        if group_dn.split(",")[0] in member_of:
            return False
        conn.modify(group_dn, {"member": [(MODIFY_ADD, [user_dn])]})
        return conn.result.get("result") == 0
    finally:
        conn.unbind()


def remove_user_from_group(user_dn, group_dn):
    """把用户移出指定 AD 安全组（回收权限，如撤销海外 VPN 开通）。

    用户本来就不在该组时返回 False，不做任何修改。
    """
    if not is_configured():
        raise BizError("未配置域控连接，无法修改用户组")
    try:
        from ldap3 import MODIFY_DELETE
    except ImportError:
        raise BizError("未安装 ldap3，执行 pip install ldap3 后可用")

    conn = make_connection()
    try:
        conn.search(user_dn, "(objectClass=user)", attributes=["memberOf"])
        member_of = ""
        if conn.entries:
            member_of = str(conn.entries[0].memberOf or "")
        if group_dn.split(",")[0] not in member_of:
            return False
        conn.modify(group_dn, {"member": [(MODIFY_DELETE, [user_dn])]})
        if conn.result.get("result") != 0:
            raise BizError(f"移出安全组失败：{conn.result.get('message', '未知原因')}")
        return True
    finally:
        conn.unbind()
