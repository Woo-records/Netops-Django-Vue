"""定时采集调度器。

启动时初始化: 建表 + 创建默认 admin 账号 + 注册采集任务。
每 COLLECT_INTERVAL_SECONDS 秒:
  1. 拉取所有 enabled=True 的系统
  2. 对每个系统创建采集器,fetch_online_users
  3. 结果写入 raw_sessions + collection_logs
  4. 触发 reconciler 刷新 unified_users
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time
from datetime import datetime, timedelta
from typing import List

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .auth import hash_password
from .config import settings
from .database import db_session, engine, Base
from .models import System, User, RawSession, CollectionLog
from .collectors.registry import get_collector
from .reconciler import reconcile_snapshot
from .ad import get_display_name


logger = logging.getLogger("scheduler")


def init_db():
    """建表 + 创建默认 admin 账号 + 初始化系统配置。"""
    Base.metadata.create_all(bind=engine)

    with db_session() as db:
        # 1. 创建默认管理员
        # ADMIN_PASSWORD 必须由环境变量注入；为空时拒绝建号（避免建成空口令账号）
        if not db.query(User).filter(User.username == settings.ADMIN_USERNAME).first():
            if not settings.ADMIN_PASSWORD:
                logger.error(
                    "ADMIN_PASSWORD 未配置，跳过创建默认管理员 %s；"
                    "请注入 ADMIN_PASSWORD 后重启", settings.ADMIN_USERNAME,
                )
            else:
                db.add(User(
                    username=settings.ADMIN_USERNAME,
                    hashed_password=hash_password(settings.ADMIN_PASSWORD),
                    is_active=True,
                ))
                db.commit()
                logger.info("default admin user created: %s", settings.ADMIN_USERNAME)

        # 2. 初始化系统配置(首次启动写入 7 个系统的占位记录)
        if db.query(System).count() == 0:
            _init_systems(db)
            logger.info("default systems initialized")


def _init_systems(db):
    """首次启动写入 3 个系统占位记录。

    名称固定，类型固定，base_url/credential 留空。
    真实接入时通过前端配置页面或直接改 DB 填入即可。
    多台 AC 时在系统配置页新增 type=ac 的记录即可（架构支持多台）。
    """
    defaults = [
        ("深信服AC-01", "ac"),
        ("Aruba-MM", "aruba_mm"),
        ("深信服aTrust", "atrust"),
    ]
    for name, type_ in defaults:
        db.add(System(
            name=name,
            type=type_,
            enabled=True,
            extra={},
        ))
    db.commit()


MAX_ATTEMPTS = 2          # 单系统单轮最多尝试次数（首次 + 1 次轮内重试）
RETRY_DELAY_SECONDS = 10  # 重试前等待，避开 AC 登录页/浏览器的瞬时抖动


def _collect_one(sys_obj, started):
    """采集单个系统，失败后隔 RETRY_DELAY_SECONDS 秒重试一次。

    返回 (system_id, success, user_count, error, attempts)。
    每个线程持独立 session，避免多线程共享 SQLAlchemy Session 的并发问题。
    重试成功的会话仍写 collected_at=started，与同轮其它系统保持同一快照时间。
    """
    last_err = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        with db_session() as db:
            log = CollectionLog(system_id=sys_obj.id, started_at=started)
            try:
                collector = get_collector(sys_obj)
                users = collector.fetch_online_users()

                for u in users:
                    # 中文姓名：优先用采集器带的，否则 AD 反查（有内存缓存）
                    display_name = u.display_name or (
                        get_display_name(u.user_name) if u.user_name else None)
                    db.add(RawSession(
                        system_id=sys_obj.id,
                        session_id=u.session_id,
                        user_name=u.user_name,
                        display_name=display_name,
                        ip=u.ip,
                        mac=u.mac,
                        device=u.device,
                        network_type=u.network_type,
                        login_at=u.login_at,
                        duration_seconds=u.duration_seconds,
                        traffic_in_bytes=u.traffic_in_bytes,
                        traffic_out_bytes=u.traffic_out_bytes,
                        raw=u.raw,
                        collected_at=started,
                    ))

                log.success = True
                log.user_count = len(users)
                log.finished_at = datetime.now()
                db.add(log)
                db.commit()
                logger.info("system %s collected %d users%s",
                            sys_obj.name, len(users),
                            f" (attempt {attempt})" if attempt > 1 else "")
                return (sys_obj.id, True, len(users), None, attempt)

            except Exception as e:
                db.rollback()
                last_err = str(e)[:1000]
                if attempt < MAX_ATTEMPTS:
                    logger.warning("system %s collect failed (attempt %d/%d), "
                                   "retry in %ds: %s", sys_obj.name, attempt,
                                   MAX_ATTEMPTS, RETRY_DELAY_SECONDS, e)
                    time.sleep(RETRY_DELAY_SECONDS)
                    continue

                log.success = False
                log.error = last_err
                log.finished_at = datetime.now()
                logger.error("system %s collect failed after %d attempts: %s",
                             sys_obj.name, MAX_ATTEMPTS, e)
                db.add(log)
                db.commit()
                return (sys_obj.id, False, 0, last_err, attempt)

    # 正常不会走到这里（循环必定 return）
    return (sys_obj.id, False, 0, last_err or "unknown error", MAX_ATTEMPTS)


_BROWSER_NAMES = ("chromium", "chromedriver", "chrome")


def _snapshot_browser_pids() -> set:
    """列出本轮开始前已存在的浏览器进程 PID。

    这些才是「上一轮残留」；本轮自己拉起的浏览器不在快照里，不会被误杀。
    用 `pgrep -x` 按进程名精确匹配，避免 -f 把命令行里只是提到 chromium
    的无关进程（grep、日志查看器等）也算进来。
    """
    pids = set()
    for name in _BROWSER_NAMES:
        try:
            out = subprocess.run(["pgrep", "-x", name], check=False,
                                 capture_output=True, text=True, timeout=5)
        except Exception:
            continue
        for token in (out.stdout or "").split():
            if token.isdigit():
                pids.add(int(token))
    pids.discard(os.getpid())
    return pids


def _is_browser_pid(pid: int) -> bool:
    """按 /proc/<pid>/comm（可执行名）二次确认，避免 PID 复用时误杀无关进程。"""
    try:
        with open(f"/proc/{pid}/comm", "r") as f:
            name = f.read().strip().lower()
    except Exception:
        return False
    return name in _BROWSER_NAMES


def _cleanup_stale_browser(stale_pids: set) -> None:
    """只清理本轮开始前就存在的浏览器进程。

    早期实现是 `pkill -9 -f chromedriver|chromium` 无条件清理，当手动「立即采集」
    与定时轮次重叠时，会把另一轮正在跑的浏览器一并杀掉，表现为
    `Max retries exceeded ... /session/...` 采集失败。改为按 PID 定向清理，
    且只在持有采集锁（已保证没有并发轮次）时调用。
    """
    killed = 0
    for pid in stale_pids:
        if not _is_browser_pid(pid):
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            killed += 1
        except (ProcessLookupError, PermissionError):
            continue
    if killed:
        logger.info("cleaned %d stale browser process(es)", killed)


# 全局采集锁：保证同一时刻只有一轮采集在跑（定时/手动共用）
_collect_lock = threading.Lock()


def collect_once(blocking: bool = True, on_start=None) -> bool:
    """跑一轮完整采集（多系统并发，Selenium 类采集器限制并发数）。

    blocking=False 时若已有采集在跑，立即返回 False（不排队）。
    on_start 在拿到锁之后、真正开始采集之前调用，供调用方更新调度状态/写审计。
    """
    if not _collect_lock.acquire(blocking=blocking):
        logger.info("collection already running, skip this round")
        return False

    try:
        if on_start is not None:
            try:
                on_start()
            except Exception:
                logger.exception("collect on_start callback failed")

        # 先快照再清理：只杀上一轮残留，不碰本轮（以及别的轮次）刚启动的浏览器
        stale_pids = _snapshot_browser_pids()
        _cleanup_stale_browser(stale_pids)

        started = datetime.now()
        logger.info("=== collection run start ===")

        with db_session() as db:
            systems: List[System] = db.query(System).filter(System.enabled.is_(True)).all()
            system_list = list(systems)  # 提前脱离 session，避免跨线程访问 ORM 对象

        # 并发采集：每个系统一个线程，独立 db_session。
        # AC / aTrust 走 Selenium，每次启动一整套 Chrome，很吃 CPU；
        # 全量并发（8 个）仍会把 CPU 打满导致会话 renderer 超时，故由
        # COLLECT_MAX_WORKERS 封顶（默认 4，可调小到 2 换稳定性）。
        from concurrent.futures import ThreadPoolExecutor
        max_workers = _max_workers_for(len(system_list))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            results = list(pool.map(lambda s: _collect_one(s, started), system_list))

        failed = 0
        for sid, ok, cnt, err, attempts in results:
            if ok:
                if attempts > 1:
                    logger.info("system %s done after retry: %d users", sid, cnt)
            else:
                failed += 1
                logger.warning("system %s failed: %s", sid, err)
        logger.info("collection run finished: %d/%d systems ok, %d failed",
                    len(results) - failed, len(results), failed)

        # 全部采集完成后，主线程统一刷新统一用户视图
        try:
            with db_session() as db:
                sessions = db.query(RawSession).filter(
                    RawSession.collected_at == started).all()
                reconcile_snapshot(db, started, sessions)
                logger.info("reconciled %d raw sessions", len(sessions))
        except Exception as e:
            logger.exception("reconcile failed: %s", e)

        logger.info("=== collection run end ===")
        return True
    finally:
        _collect_lock.release()


def is_collecting() -> bool:
    """当前是否有采集轮次在跑（供接口/前端判断）。"""
    return _collect_lock.locked()


def cleanup_old_data(retention_days: int = 30):
    """定期清理历史采集数据，释放数据库空间。

    删除 retention_days 天之前的 raw_sessions 与 collection_logs。
    默认保留最近 30 天，可通过 .env 的 DATA_RETENTION_DAYS 覆盖。
    """
    days = settings.DATA_RETENTION_DAYS if getattr(settings, "DATA_RETENTION_DAYS", None) else retention_days
    cutoff = datetime.now() - timedelta(days=days)
    try:
        with db_session() as db:
            raw_del = db.query(RawSession).filter(
                RawSession.collected_at < cutoff
            ).delete(synchronize_session=False)
            log_del = db.query(CollectionLog).filter(
                CollectionLog.started_at < cutoff
            ).delete(synchronize_session=False)
            db.commit()
        logger.info("cleanup done: removed %d raw_sessions, %d collection_logs (older than %d days)",
                    raw_del, log_del, days)
    except Exception as e:
        logger.exception("cleanup failed: %s", e)


_scheduler: BackgroundScheduler | None = None


def _is_workday(now: datetime) -> bool:
    """周一(0)~周五(4) 为工作日。"""
    return now.weekday() < 5


def _is_work_hours(now: datetime) -> bool:
    """是否处于上班时间段（工作日 9:00-18:30）。"""
    if not _is_workday(now):
        return False
    end_minute = getattr(settings, "WORKDAY_END_MINUTE", 0)
    start_ok = now.hour > settings.WORKDAY_START_HOUR or (now.hour == settings.WORKDAY_START_HOUR)
    end_ok = now.hour < settings.WORKDAY_END_HOUR or (now.hour == settings.WORKDAY_END_HOUR and now.minute < end_minute)
    return start_ok and end_ok


def _compute_interval(now: datetime) -> int:
    """根据当前时间返回下一次采集的间隔（秒）。

    工作日上班时间 → 正常间隔(5分钟)；下班/周末 → 低频间隔(30分钟)。
    """
    if _is_work_hours(now):
        return settings.COLLECT_INTERVAL_SECONDS
    return settings.OFF_HOURS_INTERVAL_SECONDS


# ---- 采集调度状态（供 API 与前端倒计时读取）----
_last_collect_at: datetime | None = None
_next_collect_at: datetime | None = None
_current_interval: int = settings.COLLECT_INTERVAL_SECONDS


def get_collect_status() -> dict:
    """返回当前采集调度状态，供前端倒计时/状态展示。"""
    now = datetime.now()
    remain = 0
    if _next_collect_at:
        remain = int((_next_collect_at - now).total_seconds())
        if remain < 0:
            remain = 0
    return {
        "now": now.isoformat(),
        "last_collect_at": _last_collect_at.isoformat() if _last_collect_at else None,
        "next_collect_at": _next_collect_at.isoformat() if _next_collect_at else None,
        "interval_seconds": _current_interval,
        "remain_seconds": remain,
        "is_work_hours": _is_work_hours(now),
    }


# ---- 串行采集线程（P1-11：让 COLLECT_INTERVAL_SECONDS 真正生效）----
_LOOP_TICK_SECONDS = 30.0   # 等待时的最大单次睡眠，便于停机与跨时段切换频率
_stop_event = threading.Event()
_collect_thread = None
_last_finished_at = None    # 上一轮采集结束时间（用于计算最小空闲 gap）


def _max_workers_for(system_count: int) -> int:
    """单轮采集的并发系统数：由 COLLECT_MAX_WORKERS 封顶，至少 1。

    AC / aTrust 走 Selenium，每个并发要起一整套 Chrome；全量并发会把 CPU
    打满导致会话 renderer 超时，所以不能直接等于系统数。
    """
    configured = int(getattr(settings, "COLLECT_MAX_WORKERS", 4) or 4)
    return min(max(1, configured), system_count) or 1


def _mark_round_started():
    """采集真正开始时更新调度状态（由 collect_once 拿到采集锁后回调）。"""
    global _last_collect_at, _next_collect_at, _current_interval
    now = datetime.now()
    _last_collect_at = now
    _current_interval = _compute_interval(now)
    _next_collect_at = now + timedelta(seconds=_current_interval)
    logger.info("collected at %s, interval=%ss, next not before %s",
                now.isoformat(), _current_interval,
                _next_collect_at.isoformat())


def _round_due_at():
    """下一轮最早可开始时间 = max(上一轮开始 + 配置间隔, 上一轮结束 + 最小空闲)。

    这样 COLLECT_INTERVAL_SECONDS 真正生效（不会被长耗时轮次吞掉），
    同时保证两轮之间至少有一小段空闲，避免上一批浏览器还没退干净就起下一批。
    """
    if _last_collect_at is None:
        return None
    due = _last_collect_at + timedelta(seconds=_current_interval)
    if _last_finished_at is not None:
        gap = int(getattr(settings, "COLLECT_MIN_GAP_SECONDS", 30) or 0)
        finished_due = _last_finished_at + timedelta(seconds=gap)
        if finished_due > due:
            due = finished_due
    return due


def _run_round():
    """串行跑一轮采集（同步等待；只由采集线程调用）。"""
    global _last_finished_at
    # blocking=True：定时轮次遇到手动采集在跑时排队等它结束，
    # 而不是每分钟抢一次锁、抢不到再打一条 skip 日志。
    ok = collect_once(blocking=True, on_start=_mark_round_started)
    if ok:
        _last_finished_at = datetime.now()
        logger.info("round finished at %s", _last_finished_at.isoformat())
    else:
        logger.info("scheduled round skipped: another collection is running")


def _collect_loop():
    """串行采集主循环：跑完一轮 -> 等到 due -> 再跑下一轮。

    为什么不用「每分钟 APScheduler tick + 同步跑采集」做定时：
    一轮采集本身要 400-560 秒（8 个系统，Selenium 登录），同步执行会占满
    APScheduler 的工作线程，max_instances=1 于是在整轮期间每分钟打一条
    "skipped: maximum number of running instances reached"（实测 24 小时 557 条），
    而 COLLECT_INTERVAL_SECONDS 看上去从未生效。
    改成单线程串行循环后：不再产生 skipped 日志，间隔严格按配置值生效。
    """
    global _current_interval, _next_collect_at
    logger.info("collect loop started: interval=%ss, off-hours=%ss, max_workers=%s, min_gap=%ss",
                settings.COLLECT_INTERVAL_SECONDS, settings.OFF_HOURS_INTERVAL_SECONDS,
                getattr(settings, "COLLECT_MAX_WORKERS", 4),
                getattr(settings, "COLLECT_MIN_GAP_SECONDS", 30))
    while not _stop_event.is_set():
        try:
            now = datetime.now()
            # 每次等待前重算：跨过 9:00 / 18:30 边界后自动切到新频率
            _current_interval = _compute_interval(now)
            due = _round_due_at()
            if due is None:
                # 首次（无历史）立即采一轮。若这一轮没跑起来（on_start 未被调用，
                # 例如手动采集正占着锁），_last_collect_at 仍为 None，
                # 必须睡一个 tick，否则循环会空转把 CPU 打满。
                _next_collect_at = now
                _run_round()
                if _last_collect_at is None:
                    _stop_event.wait(_LOOP_TICK_SECONDS)
                continue
            _next_collect_at = due
            remain = (due - now).total_seconds()
            if remain > 0:
                # 分段睡眠：stop_scheduler 能立刻打断，也能及时感知频率切换
                _stop_event.wait(min(remain, _LOOP_TICK_SECONDS))
                continue
            _run_round()
        except Exception:
            logger.exception("collect loop iteration failed")
            _stop_event.wait(_LOOP_TICK_SECONDS)
    logger.info("collect loop stopped")


def start_scheduler():
    """启动后台调度器：采集走串行线程，清理任务走 APScheduler cron。"""
    global _scheduler, _collect_thread
    if _scheduler is not None:
        return
    init_db()

    _scheduler = BackgroundScheduler()
    # 每天凌晨 3 点清理历史采集数据（保留 DATA_RETENTION_DAYS 天）
    _scheduler.add_job(
        cleanup_old_data,
        CronTrigger(hour=3, minute=0),
        id="cleanup_job",
        max_instances=1,
        coalesce=True,
    )
    _scheduler.start()

    _stop_event.clear()
    _collect_thread = threading.Thread(target=_collect_loop, name="collect-loop", daemon=True)
    _collect_thread.start()
    logger.info("scheduler started, workday interval=%ss, off-hours interval=%ss, max_workers=%s",
                settings.COLLECT_INTERVAL_SECONDS, settings.OFF_HOURS_INTERVAL_SECONDS,
                getattr(settings, "COLLECT_MAX_WORKERS", 4))


def stop_scheduler():
    global _scheduler, _collect_thread
    _stop_event.set()
    if _collect_thread is not None and _collect_thread.is_alive():
        _collect_thread.join(timeout=5)
    _collect_thread = None
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
