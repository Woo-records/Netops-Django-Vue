"""SNMP 采集频率配置。

与 ICMP 的 probe_cfg 同一套思路：间隔存 Redis（AOF 持久化，重启不丢），
页面「巡检与采集设置」可改；beat 每分钟触发 snmp_tick 滴答，到期才真正采集，
所以改频率不需要重启 worker，也不受 beat 里写死的 schedule 限制。
"""
from django.conf import settings
from django.core.cache import cache

SNMP_CFG_KEY = "snmp_cfg"
SNMP_LAST_RUN_KEY = "snmp_last_run"
MIN_INTERVAL = 1          # 分钟
MAX_INTERVAL = 1440       # 24 小时
FRESH_FLOOR_SECONDS = 30 * 60   # 保鲜期下限：30 分钟


def clamp(value):
    """把用户输入的间隔夹到 [1, 1440] 分钟。"""
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = 5
    return max(MIN_INTERVAL, min(value, MAX_INTERVAL))


def default_interval():
    """未配置时的默认间隔，可由环境变量 SNMP_INTERVAL_MINUTES 覆盖。"""
    return clamp(getattr(settings, "SNMP_INTERVAL_MINUTES", 5) or 5)


def get_snmp_cfg():
    cfg = cache.get(SNMP_CFG_KEY) or {}
    interval = cfg.get("interval_minutes")
    return {
        "interval_minutes": clamp(interval) if interval else default_interval(),
        "last_run": cache.get(SNMP_LAST_RUN_KEY),
    }


def set_snmp_cfg(interval):
    interval = clamp(interval)
    cache.set(SNMP_CFG_KEY, {"interval_minutes": interval}, None)
    # 改配置后清掉上次执行时间，下一个整分钟滴答就能跑一轮
    cache.delete(SNMP_LAST_RUN_KEY)
    return interval


def fresh_seconds():
    """SNMP 数据保鲜期：下限 30 分钟；间隔调大时按 3 轮放宽。

    否则把间隔从 5 分钟改成 60 分钟后，数据在 30 分钟就「过期」，
    巡检会一直把明明采到了指标的设备判成「无数据」。
    """
    return max(FRESH_FLOOR_SECONDS, get_snmp_cfg()["interval_minutes"] * 180)
