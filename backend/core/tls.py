"""统一 TLS 校验策略。

背景：aTrust / AC / Aruba 等内网设备清一色使用自签证书，早期实现是在每个
requests 调用上直接写死关闭校验。代价是"静默降级"——即使后来给设备换了
受信任证书、或者把内网 CA 放进了容器，也没有人会发现校验其实一直关着。

现在收敛成一个开关（优先级：Django settings > 环境变量）：

    INSECURE_TLS=1  关闭证书校验（**默认值**，等于保持现网行为）
    INSECURE_TLS=0  开启完整校验
    INSECURE_TLS_CA 指定内网 CA 的 PEM 路径（不设则用系统信任链 / REQUESTS_CA_BUNDLE）

为什么默认是 1：采集目标全部是自签证书且现网没有可用 CA，把默认改成"校验
开启"会让 aTrust 目录同步、AC 采集在下次重启后立刻全线失败。默认值必须
保持现有行为，是否收紧由运维用环境变量显式决定。

切换到"信任内网 CA"的步骤：
    # 取设备证书（自签场景直接导设备证书；有企业根 CA 时导根 CA）
    openssl s_client -showcerts -connect <设备IP>:4433 </dev/null > dev.pem
    # 方式一：放进信任库
    cp dev.pem /usr/local/share/ca-certificates/intranet-ca.crt && update-ca-certificates
    # 方式二：只给本应用用
    INSECURE_TLS=0 INSECURE_TLS_CA=/app/certs/intranet-ca.pem
然后重启 backend，观察采集是否仍然正常。

注意：本模块只提供"是否校验"这一个决策点，不做任何全局 warnings 静默——
InsecureRequestWarning 保留，便于在日志里看到哪些调用仍在降级。
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

_TRUE_VALUES = ("1", "true", "yes", "on")
_warned = False


def _env_bool(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in _TRUE_VALUES


def _setting(name):
    """读 Django settings；不在 Django 上下文里时返回 None。"""
    try:
        from django.conf import settings
    except Exception:  # noqa: BLE001  import 期/独立脚本场景
        return None
    return getattr(settings, name, None)


def insecure_tls():
    """是否关闭 TLS 校验。settings 显式配了就以 settings 为准。"""
    configured = _setting("INSECURE_TLS")
    if configured is not None:
        return bool(configured)
    return _env_bool("INSECURE_TLS", True)


def ca_bundle():
    """内网 CA / 自定义信任链路径；没配返回空串。"""
    for name in ("INSECURE_TLS_CA",):
        value = _setting(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for name in ("INSECURE_TLS_CA", "REQUESTS_CA_BUNDLE"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return ""


def verify_option():
    """给 requests 的 verify 参数。

    降级时返回 False（等价于旧实现），并在进程内只告警一次，避免每轮采集刷屏。
    """
    global _warned
    if insecure_tls():
        if not _warned:
            _warned = True
            logger.warning(
                "TLS 校验处于关闭状态（INSECURE_TLS=1，保持历史默认）：采集链路无法"
                "发现证书伪造/中间人。内网 CA 就绪后请设置 INSECURE_TLS=0 并指定 "
                "INSECURE_TLS_CA，再重启 backend 验证采集是否仍正常。"
            )
        return False
    return ca_bundle() or True


def request_kwargs(**kwargs):
    """把 verify 补进 requests 调用的关键字参数里（调用方无需关心开关）。"""
    if "verify" not in kwargs:
        kwargs["verify"] = verify_option()
    return kwargs
