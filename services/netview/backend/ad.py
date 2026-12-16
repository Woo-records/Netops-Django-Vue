"""AD 域查询 —— 反查中文姓名（displayName）。

数据源：AD / LDAP 域（连接信息由 AD_* 环境变量配置）。
用途：把各系统采集到的英文账号（sAMAccountName）反查成中文姓名，
供搜索（中文名）和展示使用。

设计要点：
- 单例连接复用，避免每次查询都重连 LDAP（采集上千用户时开销大）。
- 内存缓存 user_name -> display_name，一次采集内同一账号只查一次。
- 失败不致命：查不到/连不上返回 None，不影响采集主流程。
"""
from __future__ import annotations

import re
import threading
from typing import Optional

from .config import settings


def _escape_ldap(value: str) -> str:
    """RFC 4515 转义，拼 filter 前必须过一遍（防注入）。"""
    out = []
    for ch in str(value):
        if ch in "()*\\\x00":
            out.append("\\%02x" % ord(ch))
        else:
            out.append(ch)
    return "".join(out)


def normalize_account(user_name: str) -> str:
    """剥域前缀与后缀：DOMAIN\\user / user@example.com → user。"""
    u = (user_name or "").strip()
    if "\\" in u:
        _, _, tail = u.rpartition("\\")
        if tail.strip():
            u = tail.strip()
    # 剥 UPN 后缀：user@example.com → user
    if "@" in u:
        head = u.split("@", 1)[0]
        if head.strip():
            u = head.strip()
    return u


class ADClient:
    """线程安全的 AD 查询客户端（单例 + 缓存）。"""

    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self._conn = None
        self._cache: dict[str, Optional[str]] = {}
        self._op_lock = threading.Lock()

    @classmethod
    def instance(cls) -> "ADClient":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def _connect(self):
        try:
            from ldap3 import ALL, SIMPLE, Connection, Server
        except ImportError:
            return None
        try:
            server = Server(settings.AD_SERVER, get_info=ALL,
                            use_ssl=bool(settings.AD_USE_SSL))
            conn = Connection(
                server,
                user=settings.AD_BIND_DN,
                password=settings.AD_BIND_PASSWORD,
                authentication=SIMPLE,
                auto_bind=True,
                receive_timeout=int(settings.AD_TIMEOUT),
            )
            return conn
        except Exception:
            return None

    def _conn(self):
        if self._conn is None:
            self._conn = self._connect()
        return self._conn

    def display_name(self, user_name: str) -> Optional[str]:
        """按账号查中文姓名。查不到/连不上返回 None。"""
        account = normalize_account(user_name)
        if not account:
            return None
        # 明显不是账号形态（已是中文/含空格等）直接跳过
        if re.search(r"[\u4e00-\u9fff]", account):
            return None
        key = account.lower()

        # 并发采集下，缓存与共享 LDAP 连接都需串行访问，加锁保证线程安全
        with self._op_lock:
            if key in self._cache:
                return self._cache[key]

            result = None
            try:
                conn = self._conn()
                if conn is None:
                    self._cache[key] = None
                    return None
                conn.search(
                    settings.AD_BASE_DN,
                    f"(&(objectCategory=person)(objectClass=user)"
                    f"(sAMAccountName={_escape_ldap(account)}))",
                    attributes=["displayName", "cn"],
                )
                if conn.entries:
                    e = conn.entries[0]
                    for attr in ("displayName", "cn"):
                        if attr in e and e[attr].value is not None:
                            result = str(e[attr].value).strip()
                            if result:
                                break
            except Exception:
                result = None

            self._cache[key] = result
            return result


# 模块级单例，供采集器/reconciler 直接调用
_ad_client = ADClient()


def get_display_name(user_name: str) -> Optional[str]:
    """便捷函数：账号 → 中文姓名（带缓存）。"""
    return _ad_client.display_name(user_name)
