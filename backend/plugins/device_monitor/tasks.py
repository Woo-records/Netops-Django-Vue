"""SNMP 性能采集：按 SnmpOid 配置定时取数，写入巡检表（DeviceCheck）。

beat 每分钟触发 snmp_tick 滴答，按「采集间隔」（存 Redis，页面可改）判断是否到期，
到期才真正执行 collect_snmp：
1. 按 asset_type 分组取启用中的 SNMP 指标（device_type 为空 = 通用指标）；
2. 按「管理 IP」去重（堆叠设备多行共享一个 IP，只采一次）；
3. 线程池并行 + SnmpEngine 线程级复用：pysnmp 每次新建引擎约 0.55s 且
   受 GIL 限制导致线程并发几乎无加速（实测 16 台 100s 跑不完）；
   引擎复用后单次调用降到 ~0.12s，20 台并发 26s。不能换成进程池——
   celery prefork 子进程是 daemon，不允许再创建子进程；
4. 先 GET 一次 sysUpTime 探活——SNMP 不响应的设备直接跳过；
5. 只回写采集到值的字段，采不到的保持原值不清空；
6. 首次采不到数据不当场告警：记入待确认名单，1 分钟后由 snmp_confirm_tick
   复检，连续 CONFIRM_ROUNDS 次（默认 3 次，即「超过 2 次」）都无数据才推送
   告警。交换机 CPU 抖动、SNMP 进程重启造成的单轮空数据不再误报。

巡检历史（DeviceCheckLog）由 probe_assets 的 ICMP 巡检落快照时顺带带上
最新 CPU/内存/温度，SNMP 采集本身不额外写历史，避免日志翻倍。
"""
import logging
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from celery import shared_task
from celery.exceptions import Retry
from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from core.netops import _snmp_get, _snmp_walk
from plugins.device_monitor.models import SnmpOid, SnmpThreshold
from plugins.device_monitor.lease import RedisLease, CollectionBusy, CollectionLeaseLost

logger = logging.getLogger(__name__)

SNMP_WORKERS = 32         # 线程数：实测 32 全轮 ~63s；64 反而更慢（GIL 争用加剧）
NEG_CACHE_TTL = 1800      # 不支持/无响应的 OID 负缓存 30 分钟，期间不再重复 walk

# 线程池常驻（模块级单例）：线程不死，线程里的 SnmpEngine 也就不用每轮重建
# （每个引擎首次创建约 0.55s，32 线程首轮预热要多花 ~18s）
_EXECUTOR = None


def _neg_key(ip, oid):
    return f"snmp_neg:{ip}:{oid}"


def _get_executor():
    global _EXECUTOR
    if _EXECUTOR is None:
        _EXECUTOR = ThreadPoolExecutor(max_workers=SNMP_WORKERS)
    return _EXECUTOR
COLLECT_LOCK = "snmp_collect_lock"
COLLECT_LOCK_TTL = 120    # 持有者每 30 秒原子续租；进程消失后最多等 2 分钟
DISPATCH_LOCK = "snmp_collect_dispatch"
DISPATCH_LOCK_TTL = 1800  # 入队保留票据；不把入队当作已成功采集

# ---------------- 无数据告警的二次确认（压住单轮抖动误报） ----------------
#
# 交换机 CPU 抖一下、SNMP 进程刚重启、ACL 临时丢一个包，都会让某一轮采集
# 「探活失败」或「指标全空」。这种事不该惊动飞书群，所以无数据告警不当场发：
#   第 1 次无数据 → 只把巡检状态写成「无数据」，记入待确认名单；
#   1 分钟后 snmp_confirm_tick 复检；
#   连续 CONFIRM_ROUNDS 次（默认 3 = 首次 + 2 次复检，即「超过 2 次」）都拿不到
#   数据，才真正推送告警。
# 复检只做 SNMP 探活和取数，不改巡检状态（状态在采集轮次里已经写好）；
# 任意一次复检采到数据就立刻撤销待确认项，抖动恢复后不会补发告警。
PENDING_KEY = "snmp_alert_pending"        # {ip: {name,count,first_at,next,alerted,reason}}
PENDING_LOCK_KEY = "snmp_alert_pending_lock"
PENDING_LOCK_TTL = 60                     # 临界区只有几十毫秒，60 秒是进程被杀后的兜底
PENDING_LOCK_WAIT = 3.0                   # 等锁上限，等不到本轮跳过（下一分钟再来）
CONFIRM_DELAY = 60                        # 首次无数据后 1 分钟复检
CONFIRM_ROUNDS = 3                        # 连续无数据次数达到该值才告警（>2 次）
PENDING_MAX_AGE = 6 * 3600                # 待确认项最长保留 6 小时，防止无限累积


def _pending_load():
    """待确认名单；Redis 异常时返回空，不阻塞采集。"""
    try:
        return dict(cache.get(PENDING_KEY) or {})
    except Exception:  # noqa: BLE001
        logger.debug("读取 SNMP 待确认名单失败", exc_info=True)
        return {}


def _pending_save(data):
    try:
        cache.set(PENDING_KEY, data, None)
    except Exception:  # noqa: BLE001
        logger.debug("保存 SNMP 待确认名单失败", exc_info=True)


@contextmanager
def _pending_guard():
    """名单的读改写临界区。

    整份 dict 存在一个 key 里，采集轮次（_pending_mark/_pending_prune）和
    复检任务（confirm_snmp_pending）并发写会互相整份覆盖，必须串行。
    """
    token = uuid.uuid4().hex
    deadline = time.time() + PENDING_LOCK_WAIT
    acquired = False
    while True:
        try:
            if cache.add(PENDING_LOCK_KEY, token, timeout=PENDING_LOCK_TTL):
                acquired = True
                break
        except Exception:  # noqa: BLE001  Redis 不可用时退化为无锁
            logger.debug("获取 SNMP 待确认锁失败", exc_info=True)
            break
        if time.time() >= deadline:
            break
        time.sleep(0.05)
    try:
        yield acquired
    finally:
        if acquired:
            try:
                # 只删自己的锁：TTL 过期后可能已被别人拿到
                if cache.get(PENDING_LOCK_KEY) == token:
                    cache.delete(PENDING_LOCK_KEY)
            except Exception:  # noqa: BLE001
                logger.debug("释放 SNMP 待确认锁失败", exc_info=True)


def _pending_mark(ip, name, reason=""):
    """记一次「无数据」；返回 True 表示已达/超过告警次数，调用方需要发告警。

    第 1、2 次只累加计数并把复检时间排到 1 分钟后，返回 False；
    达到 CONFIRM_ROUNDS 次时置 alerted 并返回 True（只返回一次 True，
    后续轮次靠告警记录的「未恢复不重发」兜底）。
    """
    if not ip:
        return False
    now = time.time()
    with _pending_guard() as ok:
        if not ok:
            logger.warning("SNMP 待确认锁繁忙，%s 本次未记录", ip)
            return False
        data = _pending_load()
        item = data.get(ip) or {"count": 0, "first_at": now}
        item["count"] = int(item.get("count") or 0) + 1
        item["name"] = (name or item.get("name") or "")[:128]
        item["reason"] = (reason or item.get("reason") or "SNMP采集失败")[:128]
        fire = item["count"] >= CONFIRM_ROUNDS and not item.get("alerted")
        if item["count"] >= CONFIRM_ROUNDS:
            item["alerted"] = True
            item["next"] = None
        else:
            item["next"] = now + CONFIRM_DELAY
        data[ip] = item
        _pending_save(data)
    return fire


def _pending_prune(ips):
    """把本轮采到数据的 IP 移出待确认名单（抖动已恢复，不该再告警）。"""
    ips = set(ips)
    if not ips:
        return
    with _pending_guard() as ok:
        if not ok:
            logger.warning("SNMP 待确认锁繁忙，本轮恢复清理跳过")
            return
        data = _pending_load()
        removed = [ip for ip in ips if data.pop(ip, None) is not None]
        if removed:
            _pending_save(data)
            logger.info("SNMP 已采到数据，撤销待确认：%s", ", ".join(sorted(removed)))


def _target_rows():
    """{ip: [(key, oid), ...]}：与 _collect_snmp_once 同一口径（只取在用资产）。"""
    import plugins.urls  # noqa: F401  确保插件注册表已填充

    from plugins.device_check.models import DeviceCheck

    oid_rows = list(SnmpOid.objects.filter(enabled=True))
    by_type = {}
    for row in oid_rows:
        by_type.setdefault(row.device_type or "", []).append(row)
    jobs = {}
    for check in DeviceCheck.objects.select_related("asset"):
        asset = check.asset
        if not (asset and asset.mgmt_ip):
            continue
        if getattr(asset, "asset_state", "in_use") != "in_use":
            continue
        rows_spec = [(r.key, r.oid) for r in
                     by_type.get(asset.asset_type, []) + by_type.get("", [])]
        if rows_spec:
            jobs.setdefault(asset.mgmt_ip, rows_spec)
    return jobs


def confirm_snmp_pending():
    """对到期设备做 1 分钟复检；连续 CONFIRM_ROUNDS 次无数据才告警。

    返回 {checked, alerted, recovered, pending}，由 beat 每分钟调用。
    """
    now = time.time()
    with _pending_guard() as ok:
        if not ok:
            return {"status": "skipped", "reason": "lock_busy"}
        data = _pending_load()
        due = []
        for ip, item in list(data.items()):
            try:
                first_at = float(item.get("first_at") or now)
                next_at = item.get("next")
                due_at = float(next_at) if next_at is not None else None
            except (TypeError, ValueError):
                data.pop(ip, None)
                continue
            if now - first_at > PENDING_MAX_AGE:
                data.pop(ip, None)
            elif due_at is not None and now >= due_at and not item.get("alerted"):
                due.append(ip)
        _pending_save(data)
        pending_total = len(data)
    if not due:
        return {"checked": 0, "alerted": 0, "recovered": 0, "pending": pending_total}

    jobs = _target_rows()
    community = _default_community()
    thresholds = _load_thresholds()
    targets = [(ip, jobs[ip]) for ip in due if jobs.get(ip)]
    missing = [ip for ip in due if not jobs.get(ip)]

    results = {}
    if targets:
        executor = _get_executor()
        futures = {executor.submit(_snmp_job, ip, rows, community): ip
                   for ip, rows in targets}
        for future, ip in futures.items():
            try:
                _ip, fields = future.result(timeout=120)
            except Exception:  # noqa: BLE001  复检异常按「仍无数据」处理，绝不判恢复
                logger.debug("SNMP 复检异常：%s", ip, exc_info=True)
                fields = None
            results[ip] = fields

    alerts, recovered = [], []
    with _pending_guard() as ok:
        if not ok:
            # 结果丢了不要紧：next 仍在过去，下一分钟还会到期
            return {"status": "skipped", "reason": "lock_busy", "checked": len(results)}
        data = _pending_load()
        for ip in missing:
            # 设备已不在巡检范围（删除/停用/改类型后无匹配指标）：不再跟踪
            data.pop(ip, None)
        for ip, fields in results.items():
            item = data.get(ip)
            if not item:
                continue
            # 与采集轮次同一口径：只有采到**可比指标**才算恢复，
            # 只拿到 uptime 但 CPU/内存/温度全空仍然算「无数据」
            status = _eval_status(fields or {}, thresholds) if fields else ""
            if fields and status in ("正常", "告警", "不正常"):
                data.pop(ip, None)
                recovered.append((ip, item.get("name") or ""))
                continue
            item["count"] = int(item.get("count") or 0) + 1
            if item["count"] >= CONFIRM_ROUNDS:
                if not item.get("alerted"):
                    alerts.append((ip, item.get("name") or "", item["count"],
                                   item.get("reason") or "SNMP采集失败"))
                item["alerted"] = True
                item["next"] = None
            else:
                item["next"] = now + CONFIRM_DELAY
            data[ip] = item
        pending_total = len(data)
        _pending_save(data)

    try:
        from plugins.alerts import notify

        for ip, name, count, reason in alerts:
            notify.emit("snmp", ip, name, "SNMP无数据",
                        f"连续{count}次采不到数据（每 1 分钟复检，原因：{reason}）")
        for ip, name in recovered:
            notify.resolve("snmp", ip, name)
    except Exception:  # noqa: BLE001  告警插件异常不影响复检结果
        logger.warning("SNMP 待确认告警发送失败", exc_info=True)

    summary = {"checked": len(results), "alerted": len(alerts),
               "recovered": len(recovered), "pending": pending_total}
    logger.info("SNMP 无数据复检：%s", summary)
    return summary

# 内存利用率需要"已用/总量"两个 OID 配对换算的厂商（key: 已用 OID 前缀 -> 总量 OID 前缀）
MEMORY_TOTAL_SIBLING = {
    # Aruba sysXMemoryTable：.1.2.1=总量(KB) .1.3.1=已用(KB) .1.4.1=空闲(KB)
    "1.3.6.1.4.1.14823.2.2.1.1.1.11.1.3": "1.3.6.1.4.1.14823.2.2.1.1.1.11.1.2",
}


def _default_community():
    return getattr(settings, "SNMP_COMMUNITY", "")


def _first_number(text):
    match = re.search(r"-?\d+(?:\.\d+)?", str(text))
    return float(match.group()) if match else None


def _human_uptime(timeticks):
    """TimeTicks（百分之一秒）→ 'X天Y小时Z分'。"""
    try:
        seconds = int(float(timeticks)) // 100
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    parts = []
    if days:
        parts.append(f"{days}天")
    if hours:
        parts.append(f"{hours}小时")
    if minutes and not days:
        parts.append(f"{minutes}分")
    return "".join(parts) or "刚刚"


def _collect_oid(ip, community, oid, timeout=2):
    """取一个 OID 的原始值列表（只返回值字符串）：标量 GET，表型 walk。

    返回空的 OID 记入 Redis 负缓存（30 分钟），期间直接跳过——
    设备不支持某个指标很常见（如交换机没有 hrStorage 磁盘表），
    不缓存的话每轮都要白等一次完整超时。
    """
    from django.core.cache import cache

    neg = _neg_key(ip, oid)
    if cache.get(neg):
        return []

    if oid.endswith(".0"):
        value = _snmp_get(ip, community, oid, timeout=timeout)
        if value:
            cache.delete(neg)
            return [value]
        cache.set(neg, 1, NEG_CACHE_TTL)
        return []

    values = _snmp_walk(ip, community, oid, timeout=timeout, retries=0)
    if values:
        cache.delete(neg)
        return [value for _oid, value in values]
    # walk 空时再试一次标量 GET（有些设备把"表"实现成了单实例）
    value = _snmp_get(ip, community, oid, timeout=timeout)
    if value:
        cache.delete(neg)
        return [value]
    cache.set(neg, 1, NEG_CACHE_TTL)
    return []


def _parse_metric(key, values, oid, community, ip):
    """按指标类型把原始值解析成入库字符串；解析不出返回 ''。

    华为 hwEntityStateTable 按实体（主控/单板/电源/风扇）组织，一台设备
    walk 出几十个值，其中大量 0 = 无对应传感器/部件的实体，聚合时跳过。
    """
    if not values:
        return ""
    numbers = [n for n in (_first_number(v) for v in values) if n is not None]

    if key == "uptime":
        return _human_uptime(values[0])

    if key in ("cpu", "memory"):
        if not numbers:
            # 解析不出数字时，SNMP 检测到什么就存什么（截断），不让数据空着
            return str(values[0])[:64] if values else ""
        if key == "memory" and max(numbers) > 1000:
            # 值是 KB/Bytes 绝对量（如 Aruba sysXMemoryUsed），按配对总量换算百分比
            prefix = next((p for p in MEMORY_TOTAL_SIBLING if oid.startswith(p)), None)
            if prefix:
                total_raw = _snmp_get(ip, community, MEMORY_TOTAL_SIBLING[prefix] + ".1",
                                      timeout=2)
                total = _first_number(total_raw)
                used = sum(numbers)
                if total and used and total >= used:
                    return f"{round(used / total * 100)}%"
            # 没配到总量 OID，原样保留原始值
            return str(values[0])[:64]
        # 多实体取最大值（主控板负载代表性最强）
        return f"{round(max(numbers))}%"

    if key == "temp":
        # 0 = 实体无温度传感器，跳过；温度取所有传感器最大值
        temps = [n for n in numbers if n > 0]
        if temps:
            return f"{max(temps):.0f}℃"
        # 纯文本温度（如 Aruba "Ambient Temperature 28.00 degrees Celsius"）直接存
        return str(values[0])[:64] if values else ""

    if key in ("power", "fan"):
        # 状态枚举：华为 1=正常(供电)；只有显式 2（不正常/不供电）才算异常
        if not numbers:
            return ""
        return "异常" if 2 in numbers else "正常"

    # disk / 其他：保留原始数值
    return str(values[0]) if values else ""


def _metric_number(key, value):
    """从入库值提取可比较的数字：'16%'→16、'49℃'→49。

    cpu/memory 只认带 '%' 的值（原始文本兜底存的值提取数字会误报），
    温度文本（'28.00 degrees Celsius'）可以直接提取。
    """
    text = str(value or "")
    if key in ("cpu", "memory") and "%" not in text:
        return None
    return _first_number(text)


def _load_thresholds():
    """{key: (warning, critical)}；默认 CPU/内存 80/90、温度 60/70。"""
    thresholds = {}
    for row in SnmpThreshold.objects.all():
        thresholds[row.key] = (row.warning, row.critical)
    return thresholds


def _eval_status(fields, thresholds):
    """按阈值判定巡检状态：任一指标达严重阈值→不正常；达告警阈值→告警；
    有可比数值且都在阈值内→正常；没有可比数值→''（不动状态）。"""
    if not thresholds:
        return ""
    level = 0
    comparable = False
    for key, (warn, crit) in thresholds.items():
        n = _metric_number(key, fields.get(key))
        if n is None:
            continue
        comparable = True
        if n >= crit:
            level = 2
        elif n >= warn and level < 1:
            level = 1
    if level == 2:
        return "不正常"
    if level == 1:
        return "告警"
    return "正常" if comparable else ""


def _snmp_job(ip, rows_spec, community):
    """单台设备的采集作业（线程池里跑，不碰数据库，只做 SNMP 网络请求）。

    rows_spec: [(key, oid), ...]
    返回 (ip, {key: value})；SNMP 不响应返回 (ip, None)。
    """
    # 探活：sysUpTime 通了才继续，避免对每台不可达设备把 7 个 OID 逐个超时
    uptime_raw = _snmp_get(ip, community, "1.3.6.1.2.1.1.3.0", timeout=1, retries=1)
    if not uptime_raw:
        return ip, None

    # 注意：不要把同父表的列合并成一次父表 walk——华为 hwEntityStateTable
    # 有几十个列，父表 walk 会把整张宽表拉回来（比逐列慢 5 倍以上）
    fields = {}
    for key, oid in rows_spec:
        try:
            raw = _collect_oid(ip, community, oid)
            value = _parse_metric(key, raw, oid, community, ip)
        except Exception:  # noqa: BLE001  单个指标失败不影响其他指标
            value = ""
        if value:
            fields[key] = value
    return ip, fields


@shared_task
def snmp_tick():
    """每分钟检查间隔；只有采集完成才推进 last_run，入队票据防止重复投递。"""
    from plugins.device_monitor import config as snmp_cfg

    cfg = snmp_cfg.get_snmp_cfg()
    interval = cfg["interval_minutes"]
    now = timezone.now()
    last = cfg["last_run"]
    if last:
        elapsed = (now - last).total_seconds() / 60
        if elapsed < interval:
            return f"not due ({elapsed:.1f}/{interval} min)"
    if cache.get(COLLECT_LOCK) is not None:
        return {"status": "deferred", "reason": "lock_busy"}

    ticket = RedisLease(DISPATCH_LOCK, ttl=DISPATCH_LOCK_TTL, source="beat")
    if not ticket.acquire():
        return {"status": "queued", "reason": "already_dispatched"}
    try:
        # 与同步按钮的「持主锁后核对票据」配对，关闭检查/入队之间的竞态。
        if cache.get(COLLECT_LOCK) is not None:
            ticket.release()
            return {"status": "deferred", "reason": "lock_busy"}
        collect_snmp.apply_async(task_id=ticket.task_id)
    except Exception:
        ticket.release()
        raise
    return {"status": "queued", "task_id": ticket.task_id,
            "interval_minutes": interval}


@shared_task(bind=True, max_retries=None)
def collect_snmp(self):
    """Celery 占锁返回 RETRY；按钮直接调用则明确返回 deferred，绝不冒充完成。"""
    from plugins.device_monitor import config as snmp_cfg

    import time

    direct = self.request.called_directly
    task_id = self.request.id
    headers = dict(self.request.headers or {})
    failures = int(headers.get("snmp_failure_retries", 0))
    lease = None
    ticket_done = False
    try:
        if not direct:
            RedisLease.renew_task_ticket(DISPATCH_LOCK, task_id, DISPATCH_LOCK_TTL)
        lease = RedisLease(COLLECT_LOCK, ttl=COLLECT_LOCK_TTL,
                           task_id=task_id, source="inline" if direct else "celery")
        if not lease.acquire():
            busy = lease.busy_result()
            wait_started = float(headers.setdefault("snmp_lock_wait_started", time.time()))
            busy["deferred_seconds"] = max(0, int(time.time() - wait_started))
            log = logger.warning if busy["deferred_seconds"] >= 300 else logger.info
            log("SNMP deferred task_id=%s holder_task_id=%s lease_ttl=%s "
                "wait_seconds=%s redelivered=%s",
                task_id, busy["holder_task_id"], busy["lease_remaining_seconds"],
                busy["deferred_seconds"],
                bool((self.request.delivery_info or {}).get("redelivered")))
            if direct:
                return busy
            # busy 等待不耗尽异常重试额度；兼容升级前遗留的 1800 秒旧锁。
            raise self.retry(exc=CollectionBusy("SNMP lease is occupied"),
                             countdown=busy["retry_after_seconds"],
                             max_retries=None, headers=headers)

        if direct and cache.get(DISPATCH_LOCK) is not None:
            busy = RedisLease(DISPATCH_LOCK, ttl=DISPATCH_LOCK_TTL).busy_result()
            busy["reason"] = "already_dispatched"
            return busy
        started_at = timezone.now()
        wait_started = headers.pop("snmp_lock_wait_started", None)
        if wait_started is not None:
            logger.info("SNMP resumed task_id=%s wait_seconds=%s", task_id,
                        max(0, int(time.time() - float(wait_started))))
        lease.start_renewal()
        result = _collect_snmp_once(lease)
        lease.assert_owned()
        if result.get("status") == "completed":
            # 保留按本轮开始时间计算的间隔；只在真正完成后写，不因 busy/排队推进。
            cache.set(snmp_cfg.SNMP_LAST_RUN_KEY, started_at, None)
        ticket_done = True
        return result
    except Retry:
        raise
    except Exception as exc:
        if direct or failures >= 3:
            ticket_done = True
            raise
        headers["snmp_failure_retries"] = failures + 1
        raise self.retry(exc=exc, countdown=min(60 * (2 ** failures), 600),
                          max_retries=None, headers=headers)
    finally:
        if lease is not None:
            if ticket_done and not direct:
                try:
                    # 旧执行者失租后不得清理新执行者仍需要的排队票据。
                    lease.assert_owned()
                    RedisLease.release_task_ticket(DISPATCH_LOCK, task_id)
                except CollectionLeaseLost:
                    pass
                except Exception as exc:
                    logger.error("SNMP dispatch release failed task_id=%s type=%s",
                                 task_id, type(exc).__name__)
            lease.release()


def _collect_snmp_once(lease):
    """执行一次采集；lease 在网络等待期间续租，并在写入前验证持有者。"""
    import plugins.urls  # noqa: F401  确保插件注册表已填充
    from plugins.device_check.models import DeviceCheck

    lease.assert_owned()
    community = _default_community()
    thresholds = _load_thresholds()
    oid_rows = list(SnmpOid.objects.filter(enabled=True))
    by_type = {}
    for row in oid_rows:
        by_type.setdefault(row.device_type or "", []).append(row)

    # 按管理 IP 去重：堆叠设备多行共享一个 IP，只采一次、结果回写所有行
    jobs = {}          # ip -> rows_spec
    ip_to_checks = {}  # ip -> [DeviceCheck.id, ...]
    for check in DeviceCheck.objects.select_related("asset"):
        asset = check.asset
        if not (asset and asset.mgmt_ip):
            continue
        # 临停 / 闲置 / 报废资产不再采集，避免把停用设备刷成「无数据」并触发告警
        if getattr(asset, "asset_state", "in_use") != "in_use":
            continue
        rows_spec = [(r.key, r.oid) for r in
                     by_type.get(asset.asset_type, []) + by_type.get("", [])]
        if not rows_spec:
            continue
        jobs.setdefault(asset.mgmt_ip, rows_spec)
        ip_to_checks.setdefault(asset.mgmt_ip, []).append(check.id)
    if not jobs:
        return {"status": "skipped", "reason": "no_targets"}

    # 线程池并行 + SnmpEngine 线程级复用（见模块注释）
    results = {}
    snmp_down = set()    # SNMP 探活失败（完全无响应）
    snmp_empty = set()   # SNMP 可达但一个指标都没采到（MIB 受限 / 空值）
    executor = _get_executor()
    try:
        futures = {executor.submit(_snmp_job, ip, rows, community): ip
                   for ip, rows in jobs.items()}
        for future, ip in futures.items():
            lease.assert_owned()
            try:
                _ip, fields = future.result(timeout=300)
                if fields:                     # 采到至少一个指标
                    results[ip] = fields
                elif fields == {}:             # 探活成功但指标全空
                    snmp_empty.add(ip)
                else:                          # 探活失败（None）
                    snmp_down.add(ip)
            except SoftTimeLimitExceeded:
                raise
            except Exception:  # noqa: BLE001
                snmp_down.add(ip)
    except SoftTimeLimitExceeded:
        raise

    # 采集结果按 IP 回写所有巡检行（不覆盖为空），并记录采集时间戳；
    # 无数据的设备状态改「无数据」（ICMP 不可达的保持「不可达」不覆盖），
    # 并区分两种原因：SNMP 不可达 / SNMP 可达但指标空值
    now = timezone.now()
    changed = []
    update_fields = set()
    alarm_events, recover_events, snmp_events = [], set(), []
    log_remarks = {}                        # ip -> 该设备最新一条巡检记录的 remark
    for ip, fields in results.items():
        # 阈值判定：任一指标超阈值就把状态标成「告警」/「不正常」，
        # 正常时恢复「正常」（SNMP 能采到说明设备可达，不会误盖「不可达」）；
        # 一个可比指标都采不到（只采到 uptime 等）→ 标「无数据」，绝不返回「正常」
        status = _eval_status(fields, thresholds)
        if status:
            fields["status"] = status
        else:
            fields["status"] = "无数据"
        # 原因备注：阈值 / 部分指标空值（写进该 IP 最新一条巡检记录）
        if status in ("告警", "不正常"):
            log_remarks[ip] = f"SNMP指标超{'严重' if status == '不正常' else '告警'}阈值"
        else:
            missing = [key for key, _ in jobs.get(ip, []) if not fields.get(key)]
            log_remarks[ip] = f"SNMP指标空值：{','.join(missing[:6])}" if missing else ""
        for check_id in ip_to_checks.get(ip, []):
            changed.append((check_id, fields, True, "collected"))
            update_fields.update(fields.keys())
            update_fields.add("snmp_time")
            update_fields.add("remark")
    for ip, remark, kind in ((ip, "SNMP 不可达", "down") for ip in snmp_down):
        log_remarks[ip] = remark
        for check_id in ip_to_checks.get(ip, []):
            changed.append((check_id, {"status": "无数据", "remark": remark}, False, kind))
            update_fields.update({"status", "remark"})
    for ip, remark, kind in ((ip, "SNMP 可达但指标为空", "empty")
                             for ip in snmp_empty):
        log_remarks[ip] = remark
        for check_id in ip_to_checks.get(ip, []):
            changed.append((check_id, {"status": "无数据", "remark": remark}, False, kind))
            update_fields.update({"status", "remark"})

    # 本轮采到可比指标（正常/告警/不正常）的设备撤销待确认：SNMP 已恢复
    _pending_prune([ip for ip, fields in results.items()
                    if fields.get("status") in ("正常", "告警", "不正常")])

    lease.assert_owned()
    if changed:
        checks = DeviceCheck.objects.in_bulk([cid for cid, *_ in changed])
        to_update = []
        for check_id, fields, collected, kind in changed:
            check = checks.get(check_id)
            if not check:
                continue
            old_status = check.status
            for field, value in fields.items():
                setattr(check, field, value)
            if collected:
                check.snmp_time = now
            # ICMP 已判「不可达」的设备，SNMP 无数据不把它洗成「无数据」
            if not collected and old_status == "不可达":
                check.status = "不可达"
                check.remark = "ICMP 不可达"
            # 告警钩子：阈值/SNMP 无数据的「状态变化沿」+ 恢复闭环
            name = check.asset.name if check.asset else None
            mgmt_ip = check.asset.mgmt_ip if check.asset else None
            if collected and fields.get("status") in ("告警", "不正常") \
                    and old_status not in ("告警", "不正常"):
                level = "严重" if fields["status"] == "不正常" else "告警"
                detail = "; ".join(f"{k}={fields[k]}" for k in
                                   ("cpu", "memory", "temp") if fields.get(k))
                alarm_events.append((mgmt_ip, name, level,
                                     f"SNMP指标超阈值（{detail or '见巡检详情'}）"))
            elif collected and old_status in ("告警", "不正常") \
                    and fields.get("status") == "正常":
                recover_events.add(("threshold", mgmt_ip, name))
            elif collected and old_status in ("无数据", "", None) \
                    and fields.get("status") in ("正常", "告警", "不正常"):
                recover_events.add(("snmp", mgmt_ip, name))
            elif collected and old_status == "正常" \
                    and fields.get("status") == "无数据":
                # 之前有数据，这轮采不到可比指标（SNMP 空值）
                snmp_events.append((mgmt_ip, name))
            elif not collected and old_status not in ("不可达", "无数据", "", None):
                # 之前有数据，这轮突然采不到（之前就是「无数据」的不再重复告警）
                snmp_events.append((mgmt_ip, name))
            # 只要本轮 SNMP 采到了可比指标，就把该 IP 的 SNMP 告警闭环；
            # 不再要求上一条状态恰好是「无数据」（中间可能被 ICMP 改过）
            if collected:
                if fields.get("status") in ("正常", "告警", "不正常"):
                    recover_events.add(("snmp", mgmt_ip, name))
                if fields.get("status") == "正常":
                    recover_events.add(("threshold", mgmt_ip, name))
            to_update.append(check)
        if to_update:
            lease.assert_owned()
            DeviceCheck.objects.bulk_update(to_update, list(update_fields))

    # 把本轮 SNMP 结果回写到各 IP 最新一条巡检记录的原因栏
    lease.assert_owned()
    _update_latest_log_remarks(log_remarks, lease=lease)

    # 告警通知（alerts 插件可选，异常时忽略，不阻塞采集）
    lease.assert_owned()
    try:
        from plugins.alerts import notify

        for ip, name, level, content in alarm_events:
            lease.assert_owned()
            notify.emit("threshold", ip, name, "设备指标告警", content, level=level)
        for ip, name in snmp_events:
            lease.assert_owned()
            # 首次无数据只记入待确认名单（1 分钟后复检），不直接推送
            if _pending_mark(ip, name, "SNMP采集失败"):
                notify.emit("snmp", ip, name, "SNMP无数据",
                            f"连续{CONFIRM_ROUNDS}次采不到数据（每 1 分钟复检）")
        for snmp_kind, ip, name in recover_events:
            lease.assert_owned()
            notify.resolve(snmp_kind, ip, name)
    except (SoftTimeLimitExceeded, CollectionLeaseLost):
        raise
    except Exception:  # noqa: BLE001
        pass

    summary = {"status": "completed", "targets": len(jobs), "collected_ips": len(results),
               "snmp_down": len(snmp_down), "snmp_empty": len(snmp_empty)}
    logger.info("SNMP 采集完成：%s", summary)
    return summary


@shared_task
def snmp_confirm_tick():
    """每分钟滴答：对首次采不到数据的设备做 1 分钟复检。

    连续 CONFIRM_ROUNDS 次（默认 3，「超过 2 次」）都无数据才发告警；
    中间任意一次采到数据就撤销待确认，单轮抖动不再误报。
    """
    return confirm_snmp_pending()


def pending_mark_snmp(ip, name, reason="SNMP采集失败"):
    """供其它巡检路径复用同一套二次确认（ICMP 巡检发现 SNMP 数据过期）。

    返回 True 表示已达告警次数，调用方此时才真正推送。
    """
    return _pending_mark(ip, name, reason)


def _latest_log_rows(ips):
    """每个本轮 IP 用有序标量子查询取一个 ID，外层只读这些主键。

    按 200 个 IP 分批限制 SQL 大小和返回行数，不对全历史做窗口排序，
    也不对整组 IP 施加可能漏设备的全局 LIMIT。
    """
    from django.db.models import Subquery
    from plugins.device_check.models import DeviceCheckLog

    ips = list(dict.fromkeys(ips))
    for start in range(0, len(ips), 200):
        latest_ids = [Subquery(
            DeviceCheckLog.objects.filter(ip=ip).order_by("-time", "-id")
            .values("id")[:1]) for ip in ips[start:start + 200]]
        yield from (DeviceCheckLog.objects.filter(pk__in=latest_ids).order_by()
                    .values("ip", "id"))


def _update_latest_log_remarks(remarks, lease=None):
    """批量更新本轮 IP 的最新记录；数据库异常交给任务重试，避免静默遗漏。"""
    if not remarks:
        return
    from plugins.device_check.models import DeviceCheckLog

    latest = {row["ip"]: row["id"] for row in _latest_log_rows(list(remarks))}
    to_update = [DeviceCheckLog(pk=log_id, remark=remarks[ip])
                 for ip, log_id in latest.items()]
    if to_update:
        if lease is not None:
            lease.assert_owned()
        DeviceCheckLog.objects.bulk_update(to_update, ["remark"], batch_size=200)
    logger.info("SNMP latest-log remarks targets=%s returned=%s", len(remarks), len(latest))
