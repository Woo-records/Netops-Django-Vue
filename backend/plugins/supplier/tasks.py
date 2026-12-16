"""定时任务：供应商 OU / VPN 组每周自动同步。

账号创建依赖「供应商管理」里的 OU 与 VPN 组：域控新增/改名供应商后，
如果没人点页面上的「从域控同步」，建号页的供应商下拉就选不到（或 VPN 组是空的）。
每周自动跑一次，保持和域控一致。
"""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(autoretry_for=(Exception,), max_retries=3,
             retry_backoff=60, retry_backoff_max=600, retry_jitter=True)
def sync_suppliers():
    from plugins.supplier.sync import sync_suppliers as _sync

    try:
        result = _sync()
    except Exception as exc:  # noqa: BLE001  域控不可用不能把 beat 打挂
        logger.warning("供应商自动同步失败", exc_info=True)
        return f"error: {exc}"
    logger.info("供应商自动同步完成：%s", result)
    return result
