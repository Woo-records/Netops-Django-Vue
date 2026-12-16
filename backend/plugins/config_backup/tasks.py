"""配置备份后台任务。

批量备份几十上百台交换机时，单台要 SSH 进去抓配置（还带 3 次重试），
放在 HTTP 请求里必然超过前端/nginx 超时（180s）。这里改成：
接口只负责把行标成「排队中」并投递任务，worker 慢慢跑，页面自动刷新看结果。
"""
import logging
import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

BACKUP_LOCK = "config_backup_lock"
BACKUP_LOCK_TTL = 6600      # 覆盖本任务6000秒硬限时；避免仍在备份时锁已过期
LAST_RESULT_KEY = "config_backup_last_result"


def _run_backup(pair):
    from plugins.config_backup.api import _backup_with_retry
    obj, ip = pair
    try:
        return obj, _backup_with_retry(ip, vendor=obj.asset.vendor)
    except Exception as exc:  # 单目标软件/文件错误不能抹掉整批已成功的结果
        return obj, (None, "unexpected: " + type(exc).__name__)



@shared_task(bind=True, soft_time_limit=5400, time_limit=6000, max_retries=None,
             acks_late=True, reject_on_worker_lost=True)
def backup_configs(self, ids=None):
    """按 ConfigBackup.id 列表备份；ids 为空表示全部。

    批量备份天然可能跑很久（几十台 × 单台 3 次重试），单独放宽到
    软 90 分钟 / 硬 100 分钟，不吃全局的 15/20 分钟上限。
    """
    from plugins.config_backup.api import BACKUP_DIR
    from plugins.config_backup.models import ConfigBackup, ConfigBackupLog
    from plugins.config_backup.storage import batch_summary
    from plugins.device_monitor.lease import CollectionLeaseLost, RedisLease

    lease = RedisLease(BACKUP_LOCK, ttl=BACKUP_LOCK_TTL, task_id=self.request.id,
                       source="backup", max_runtime=6000)
    if not lease.acquire():
        busy = lease.busy_result()
        if self.request.called_directly:
            return busy
        raise self.retry(countdown=busy["retry_after_seconds"], max_retries=None)

    try:
        queryset = ConfigBackup.objects.select_related("asset")
        if ids:
            queryset = queryset.filter(pk__in=ids)
        rows = [(obj, obj.asset.mgmt_ip) for obj in queryset
                if obj.asset_id and obj.asset.mgmt_ip and not obj.asset.backup_exempt]
        if not rows:
            return "no targets"

        # 堆叠/多成员设备可能共用同一个管理 IP：同一 IP 一次只 SSH 一次，
        # 结果回写给所有对应行，避免 32 并发时同一台设备被同时连多次触发会话上限。
        by_ip = {}
        for obj, ip in rows:
            by_ip.setdefault(ip, []).append(obj)
        work_items = list(by_ip.items())  # [(ip, [obj, ...]), ...]

        lease.assert_owned()
        # 全部先置排队中；只有真正在跑的窗口标成备份中，其余保持排队中
        ConfigBackup.objects.filter(pk__in=[obj.pk for obj, _ip in rows]).update(
            status="排队中", update_datetime=timezone.now())

        # 滑动窗口（并发数见 settings.CONFIG_BACKUP_WORKERS，默认 32）：
        # 每完成一台立刻写库（状态/文件/日志），页面 5 秒轮询即可看到该台结果。
        success, failures, finished = 0, [], 0
        max_workers = max(1, min(int(getattr(settings, "CONFIG_BACKUP_WORKERS", 32) or 32), 64))
        index = 0
        pending = {}
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            def _submit_next():
                nonlocal index
                while len(pending) < max_workers and index < len(work_items):
                    ip, objs = work_items[index]
                    index += 1
                    lease.assert_owned()
                    ConfigBackup.objects.filter(pk__in=[o.pk for o in objs]).update(
                        status="备份中", update_datetime=timezone.now())
                    pending[pool.submit(_run_backup, (objs[0], ip))] = objs

            _submit_next()
            while pending:
                done, _ = wait(list(pending), return_when=FIRST_COMPLETED)
                for future in done:
                    objs = pending.pop(future)
                    try:
                        _, (filename, message) = future.result()
                    except Exception as exc:  # noqa: BLE001
                        filename, message = None, "unexpected: " + type(exc).__name__
                    status_text = ("成功" if filename else f"失败：{message}")[:250]
                    now = timezone.now()
                    lease.assert_owned()
                    for obj in objs:
                        # 错误原因可能是一整段 netmiko 异常，截断到字段长度内，避免整批写入失败
                        obj.status = status_text
                        update_fields = ["status", "update_datetime"]
                        if filename:
                            obj.filename = filename
                            obj.path = BACKUP_DIR
                            update_fields += ["filename", "path"]
                            success += 1
                        else:
                            failures.append(message)
                        obj.update_datetime = now
                        obj.save(update_fields=update_fields)
                        ConfigBackupLog.objects.create(
                            asset_name=obj.asset.name, ip=obj.asset.mgmt_ip,
                            hostname=obj.asset.hostname, filename=filename or "",
                            status=status_text)
                        finished += 1
                _submit_next()

        summary = batch_summary(finished, success, failures)
        summary["finished_at"] = timezone.now().isoformat()
        cache.set(LAST_RESULT_KEY, summary, timeout=60 * 86400)
        # 持久日志与backup_config状态明确表示部分失败；此处不调用通知投递器。
        if summary["failed"]:
            logger.error("配置备份失败告警：%s", summary)
        else:
            logger.info("配置备份完成：%s", summary)
        return summary
    except CollectionLeaseLost:
        if self.request.called_directly:
            return {"status": "deferred", "reason": "lease_lost"}
        raise self.retry(countdown=60, max_retries=None)
    finally:
        lease.release()
        _cleanup_old_backups()


def _cleanup_old_backups():
    """按页面配置的保留天数清理历史配置文件与记录（只删 backups 目录）。"""
    try:
        from plugins.config_backup.api import BACKUP_DIR
        from plugins.config_backup.models import ConfigBackupLog, ConfigBackupSchedule

        days = max(1, int(ConfigBackupSchedule.load().retention_days or 30))
        cutoff = timezone.now() - timedelta(days=days)
        if os.path.isdir(BACKUP_DIR):
            for name in os.listdir(BACKUP_DIR):
                path = os.path.join(BACKUP_DIR, name)
                if os.path.isfile(path) and os.path.getmtime(path) < cutoff.timestamp():
                    os.remove(path)
        ConfigBackupLog.objects.filter(time__lt=cutoff).delete()
    except Exception:  # noqa: BLE001  清理失败不影响备份结果
        logger.warning("清理过期备份失败", exc_info=True)


@shared_task
def config_backup_tick():
    """每分钟滴答：到点就按页面配置投递一轮定时备份。"""
    from core.schedule import due_minutes_ago
    from plugins.config_backup.models import ConfigBackup, ConfigBackupSchedule

    cfg = ConfigBackupSchedule.load()
    if not cfg.enabled:
        return "disabled"
    # 项目 USE_TZ=False：timezone.now() 已经是本地时间（naive），
    # 不能再套 localtime()，否则 ValueError: localtime() cannot be applied to a naive datetime
    now = timezone.now()
    # 到点后 10 分钟内都算到期：备份任务本身几分钟，tick 很容易被自己的上一轮挤掉
    if due_minutes_ago(now, int(cfg.hour or 0), int(cfg.minute or 0)) < 0:
        return "not due"
    if cfg.last_run and cfg.last_run.date() == now.date():
        return "already run today"

    mode = cfg.mode or "daily"
    if mode == "interval":
        interval = max(1, int(cfg.interval_days or 3))
        elapsed = (now.date() - cfg.last_run.date()).days if cfg.last_run else interval
        if elapsed < interval:
            return f"interval not due ({elapsed}/{interval} days)"
    elif mode == "weekly":
        days = [item.strip() for item in (cfg.weekdays or "").split(",") if item.strip()]
        if not days:
            return "weekday not configured"
        if str(now.isoweekday()) not in days:
            return "weekday not due"
    cfg.last_run = now
    cfg.save(update_fields=["last_run"])

    qs = ConfigBackup.objects.select_related("asset").exclude(
        asset__mgmt_ip__isnull=True).exclude(asset__mgmt_ip="").exclude(
        asset__backup_exempt=True)
    if cfg.scope == "in_use":
        qs = qs.filter(asset__asset_state="in_use")
    ids = list(qs.values_list("pk", flat=True))
    if not ids:
        return "no targets"
    ConfigBackup.objects.filter(pk__in=ids).update(status="排队中")
    backup_configs.delay(ids)
    return f"dispatched {len(ids)}"
