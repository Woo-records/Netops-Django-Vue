"""采集器抽象基类。

所有系统采集器继承 BaseCollector，统一接口：
    fetch_online_users() -> List[OnlineUser]

OnlineUser 是标准化后的用户对象，避免各系统字段差异影响上层逻辑。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional

# 非十六进制字符（冒号、横杠、点、空格等分隔符一并去掉）
_MAC_NOISE_RE = re.compile(r"[^0-9a-f]")


def normalize_mac(value) -> Optional[str]:
    """把 MAC 统一成 aa:bb:cc:dd:ee:ff（小写、冒号分隔）。

    现网 AC 返回 `A0-B1-C2-D3-E4-F5`，Aruba 返回 `a0:b1:c2:d3:e4:f5`，
    同一块网卡两种写法。UnifiedUser.mac 的匹配是严格相等，不统一就会
    被拆成两台设备（实测 1548 条用横杠、1640 条用冒号）。
    非法/不完整值返回 None，避免脏值进入匹配键。
    """
    if not value:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    hexs = _MAC_NOISE_RE.sub("", text.replace("0x", ""))
    if len(hexs) != 12:
        return None
    return ":".join(hexs[i:i + 2] for i in range(0, 12, 2))


@dataclass
class OnlineUser:
    """标准化的在线用户对象。"""
    session_id: Optional[str] = None       # 系统侧会话 ID
    user_name: Optional[str] = None       # 用户名
    display_name: Optional[str] = None    # 中文姓名（优先从 AD 拿，采集器可先留空）
    ip: Optional[str] = None              # 用户 IP
    mac: Optional[str] = None             # 用户 MAC
    device: Optional[str] = None          # 设备/主机名
    network_type: Optional[str] = None    # wired / wireless / vpn / guest / unknown
    login_at: Optional[datetime] = None   # 登录时间
    duration_seconds: Optional[int] = None
    traffic_in_bytes: Optional[int] = None
    traffic_out_bytes: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict)  # 原始 API 响应

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        if self.login_at:
            d["login_at"] = self.login_at.isoformat()
        return d


class BaseCollector:
    """采集器基类。子类必须实现 fetch_online_users。"""

    # 子类必须设置的类属性
    SYSTEM_TYPE: str = "base"  # ac / aruba_mm / atrust

    def __init__(
        self,
        system_id: int,
        name: str,
        base_url: Optional[str] = None,
        username: Optional[str] = None,
        credential: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        timeout: int = 30,
    ):
        self.system_id = system_id
        self.name = name
        self.base_url = (base_url or "").rstrip("/")
        self.username = username
        self.credential = credential
        self.extra = extra or {}
        self.timeout = timeout

    def fetch_online_users(self) -> List[OnlineUser]:
        """拉取当前在线用户列表。

        子类必须实现。失败时抛异常，由调度器捕获并记日志。
        """
        raise NotImplementedError

    # 工具方法
    @staticmethod
    def safe_get(d: Dict[str, Any], *keys, default=None):
        """嵌套字典安全取值。"""
        cur = d
        for k in keys:
            if not isinstance(cur, dict):
                return default
            cur = cur.get(k)
            if cur is None:
                return default
        return cur
