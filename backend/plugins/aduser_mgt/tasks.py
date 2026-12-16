"""定时任务：账号快照自动同步 + 密码到期邮件提醒。

由 CELERY_BEAT_SCHEDULE（config/settings.py）触发：
- 同步每小时 50 分一次，与页面上「从域控同步账号」按钮共用同一函数
  （放在 50 分是为了 16:00 发信时用的是 10 分钟内的新数据，天数不会差一天）；
- 邮件提醒每分钟滴答一次，到页面配置的时间点且当天没发过才真正发。
"""
import datetime as _dt
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(autoretry_for=(Exception,), max_retries=3,
             retry_backoff=60, retry_backoff_max=600, retry_jitter=True)
def sync_ad_accounts():
    from plugins.aduser_mgt.sync import sync_gz_accounts

    result = sync_gz_accounts()
    logger.info("定时同步账号完成：%s", result)
    return result


@shared_task
def ad_mail_tick():
    """每分钟检查一次：到点、启用、当天未发过 → 发一轮提醒。

    每天 16:00 按配置档位（默认 1/3/7/15 天）发送提醒，
    但时间/档位/SMTP 全部来自页面配置。
    """
    from core.schedule import due_minutes_ago, parse_hhmm
    from plugins.aduser_mgt import mailer
    from plugins.aduser_mgt.models import AdMailConfig

    cfg = AdMailConfig.load()
    if not cfg.enabled:
        return "disabled"
    now = _dt.datetime.now()   # USE_TZ=False，直接取本地时间
    # 到点后 10 分钟内都算到期：worker 只有 2 个槽，tick 可能被排队挤过那一分钟
    hour, minute = parse_hhmm(cfg.send_time or "16:00")
    if due_minutes_ago(now, hour, minute) < 0:
        return "not yet"
    if mailer.sent_today():
        return "already sent today"

    # 先占位再发：避免同一分钟内多个 worker 重复发；失败时清掉标记等下一轮重试
    mailer.mark_sent_today()
    try:
        result = mailer.send_round(cfg)
    except Exception as exc:  # noqa: BLE001  发信异常不能把 beat 打挂
        from django.core.cache import cache

        cache.delete(mailer.SENT_DATE_KEY)
        logger.warning("密码到期邮件发送异常", exc_info=True)
        cfg.last_run_at = now
        cfg.last_result = f"执行异常：{str(exc)[:200]}"
        cfg.save(update_fields=["last_run_at", "last_result"])
        return "error"
    cfg.last_run_at = now
    cfg.last_result = mailer.summary_text(result)
    cfg.save(update_fields=["last_run_at", "last_result"])
    logger.info("密码到期邮件提醒完成：%s", cfg.last_result)
    return cfg.last_result
