"""定时任务的时间窗口工具。

worker 只有 2 个并发槽（`celery --concurrency=2`），而 collect_snmp 一轮要
1~2 分钟、配置备份几十台交换机要几分钟。分钟级的 tick（`crontab(minute="*")`）
很容易被排到队列后面：原来的判定是 `now.strftime("%H:%M") == send_time`，
一旦跨过那一分钟就永远不成立，当天的邮件/备份就**静默跳过**，事后完全看不出来。

改成「到点后 window 分钟内都算到期」，再配合各任务自己的「当日已执行」标记
（Redis 占位 / last_run），既不会漏发也不会重复发。
"""
from datetime import datetime

import logging
logger = logging.getLogger(__name__)

DUE_WINDOW_MINUTES = 10


def due_minutes_ago(now: datetime, hour: int, minute: int,
                    window: int = DUE_WINDOW_MINUTES) -> int:
    """now 距当天 hour:minute 已经过了几分钟；尚未到点或已超窗口返回 -1。"""
    try:
        due = now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    except (TypeError, ValueError):
        return -1
    minutes = int((now - due).total_seconds() // 60)
    if 0 <= minutes < window:
        return minutes
    return -1


def parse_hhmm(value, default=(16, 0)):
    """把 "16:00" / "9:5" 解析成 (hour, minute)；解析失败返回 default。"""
    try:
        hh, mm = str(value).strip().split(":")[:2]
        hour, minute = int(hh), int(mm)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (AttributeError, TypeError, ValueError):
        logger.debug("忽略非关键异常", exc_info=True)
    return default
