"""设备连通性自动探测（ICMP）。

配置（开关/间隔）由用户在页面「自动探测设置」里保存到 Redis；
beat 每分钟触发 probe_tick 滴答，按配置判断是否到期，到期才真正执行
ICMP 探测——与各设备页面的「批量探测」按钮共用 run_batch_ping。
"""
import logging

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone

from plugins.device_check.api import (DEFAULT_PROBE_CFG, PROBE_CFG_KEY,
                                      PROBE_LAST_RUN_KEY)

logger = logging.getLogger(__name__)

# 自动探测范围：设备管理相关台账（各自配置了 ping_field/状态回写字段）
PROBE_SCOPE = ["device_info", "network_device", "assets", "iot_device", "internet_line"]


@shared_task(autoretry_for=(Exception,), max_retries=3,
             retry_backoff=60, retry_backoff_max=600, retry_jitter=True)
def probe_asset(asset_id):
    """单台资产立即补测一次（资产从临停/闲置改回「在用」时触发）。"""
    from plugins.assets.api import _probe_now
    from plugins.assets.models import Asset

    asset = Asset.objects.filter(pk=asset_id).first()
    if not asset or asset.asset_state != "in_use":
        return "skip"
    _probe_now(asset)
    return "done"


@shared_task
def probe_tick():
    """每分钟滴答：自动探测已开启且距上次执行 ≥ 间隔分钟数时执行一轮。"""
    cfg = {**DEFAULT_PROBE_CFG, **(cache.get(PROBE_CFG_KEY) or {})}
    if not cfg.get("enabled"):
        return "disabled"

    interval = int(cfg.get("interval_minutes") or 60)
    now = timezone.now()
    last = cache.get(PROBE_LAST_RUN_KEY)
    if last:
        elapsed = (now - last).total_seconds() / 60
        if elapsed < interval:
            return f"not due ({elapsed:.1f}/{interval} min)"

    # 先记时间再执行，防止上一轮还没跑完滴答又重复触发
    cache.set(PROBE_LAST_RUN_KEY, now, None)

    import plugins.urls  # noqa: F401  确保插件注册表已填充
    from core.mixins import run_batch_ping
    from core.registry import REGISTRY

    report = {}
    shared = None
    shared_ids = []
    before_online = {}
    for key in PROBE_SCOPE:
        meta = REGISTRY.get(key)
        if not meta:
            continue
        viewset = meta.viewset()
        if not viewset.get_queryset().exists():
            continue
        # 设备管理这一轮顺手把 ping 结果带出来，供巡检/告警复用（同一批 IP 不重复探测）
        result = run_batch_ping(viewset, include_results=(key == "assets"))
        if key == "assets":
            shared = result.pop("results", {})
            shared_ids = result.pop("ids", [])
            before_online = result.pop("before_online", {})
            # 与页面「批量探测」共用收尾：写巡检快照 + 按状态变化发离线/恢复告警
            hook = getattr(viewset, "after_batch_ping", None)
            if hook:
                hook(shared_ids, shared, before_online)
        if result["total"]:
            report[key] = result

    if not report:
        return "no targets"
    logger.info("自动探测完成：%s", report)
    return report
