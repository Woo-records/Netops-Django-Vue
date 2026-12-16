"""Mock 数据生成器。

无真实 API 时使用，让整套流程跑通以便看效果。
生成稳定但会变化的虚拟用户数据：
- 每个系统有固定的"用户池"
- 每次采集只随机激活其中一部分（模拟用户上下线）
- 字段值有真实感的格式
"""
from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta
from typing import List

from .base import BaseCollector, OnlineUser


# 模拟用户池：用户名 + 部门
_MOCK_USERS = [
    ("zhangsan", "财务部"),
    ("lisi", "研发部"),
    ("wangwu", "研发部"),
    ("zhaoliu", "市场部"),
    ("qianqi", "市场部"),
    ("sunba", "运维部"),
    ("zhoujiu", "运维部"),
    ("wush", "研发部"),
    ("liulei", "财务部"),
    ("chenyy", "研发部"),
    ("yangzl", "市场部"),
    ("huangj", "运维部"),
    ("zhaoq", "研发部"),
    ("wuxiao", "财务部"),
    ("zhengdy", "市场部"),
    ("fengli", "运维部"),
    ("songjia", "研发部"),
    ("caoming", "财务部"),
    ("tanwei", "市场部"),
    ("luxin", "运维部"),
    ("guoyu", "研发部"),
    ("masheng", "财务部"),
    ("linfeng", "市场部"),
    ("xiejun", "运维部"),
]


def _mac_from_username(username: str, salt: str) -> str:
    """根据用户名+盐生成稳定的 MAC 地址。"""
    h = hashlib.md5(f"{username}:{salt}".encode()).hexdigest()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)).upper()


def _ip_from_index(idx: int) -> str:
    """根据索引生成稳定的 IP。"""
    return f"10.20.{(idx // 200) + 1}.{(idx % 200) + 10}"


class MockCollector(BaseCollector):
    """Mock 采集器，生成模拟在线用户数据。"""

    SYSTEM_TYPE = "mock"

    def fetch_online_users(self) -> List[OnlineUser]:
        # 用 system_id 作种子,让每个系统的用户池相对独立但稳定
        rng = random.Random(self.system_id * 13 + 7)
        # 每次采集随机激活 30%-80% 的用户
        active_ratio = rng.uniform(0.3, 0.8)
        active_count = max(1, int(len(_MOCK_USERS) * active_ratio))
        active_users = rng.sample(_MOCK_USERS, active_count)

        now = datetime.now()
        result: List[OnlineUser] = []
        for idx, (username, dept) in enumerate(active_users):
            # MAC 由用户名+system_id 稳定生成
            mac = _mac_from_username(username, str(self.system_id))
            ip = _ip_from_index(self.system_id * 30 + idx)
            # 登录时间随机在 5分钟~8小时前
            login_minutes = rng.randint(5, 8 * 60)
            login_at = now - timedelta(minutes=login_minutes)
            duration = int((now - login_at).total_seconds())
            traffic_in = rng.randint(1024 * 100, 1024 * 1024 * 50)
            traffic_out = rng.randint(1024 * 100, 1024 * 1024 * 30)
            result.append(OnlineUser(
                session_id=f"{self.system_id}-{username}-{int(login_at.timestamp())}",
                user_name=username,
                ip=ip,
                mac=mac,
                device=f"{username}-{'PC' if rng.random() > 0.3 else 'Mobile'}",
                login_at=login_at,
                duration_seconds=duration,
                traffic_in_bytes=traffic_in,
                traffic_out_bytes=traffic_out,
                raw={"department": dept, "source": "mock"},
            ))
        return result
