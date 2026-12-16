"""采集器注册表 / 工厂。

根据 system.type + 全局 USE_REAL_COLLECTORS 配置返回对应采集器实例。
USE_REAL_COLLECTORS=False 时所有系统统一用 MockCollector。
"""
from __future__ import annotations

from typing import Dict, Optional, Type

from .base import BaseCollector
from .mock_data import MockCollector
from .ac import ACCollector
from .aruba_mm import ArubaMMCollector
from .atrust import ATrustCollector
from ..config import settings


_REAL_COLLECTORS: Dict[str, Type[BaseCollector]] = {
    "ac": ACCollector,
    "aruba_mm": ArubaMMCollector,
    "atrust": ATrustCollector,
}


def get_collector(system) -> BaseCollector:
    """根据 System ORM 对象返回采集器实例。

    system 必须有: id, name, type, base_url, username, credential, extra
    """
    if not settings.USE_REAL_COLLECTORS:
        return MockCollector(
            system_id=system.id,
            name=system.name,
            timeout=settings.COLLECT_TIMEOUT_SECONDS,
        )

    cls = _REAL_COLLECTORS.get(system.type)
    if cls is None:
        # 未知类型回退 mock,避免影响整体采集
        return MockCollector(
            system_id=system.id,
            name=system.name,
            timeout=settings.COLLECT_TIMEOUT_SECONDS,
        )

    # AC 全局默认凭据回退：System 表未填时用 .env 的 AC_* 配置
    base_url = system.base_url
    username = system.username
    credential = system.credential
    if system.type == "ac":
        base_url = base_url or settings.AC_BASE_URL or None
        username = username or settings.AC_USER or None
        credential = credential or settings.AC_PASSWORD or None

    return cls(
        system_id=system.id,
        name=system.name,
        base_url=base_url,
        username=username,
        credential=credential,
        extra=system.extra or {},
        timeout=settings.COLLECT_TIMEOUT_SECONDS,
    )
