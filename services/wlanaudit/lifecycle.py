"""One scheduler and a shared OS lock for scheduled and manual audit jobs."""
import copy
from datetime import datetime
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import uuid

from schedule_policy import WorkingHoursSchedule

try:
    import fcntl
except ImportError:  # Windows unit-test support; production uses Linux flock.
    fcntl = None
    import msvcrt


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


class FileLock:
    def __init__(self, path):
        self.path = Path(path)
        self.fd = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
        fd = os.open(str(self.path), flags, 0o600)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b'0')
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except (BlockingIOError, OSError):
            os.close(fd)
            return False
        self.fd = fd
        return True

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


class StateStore:
    def __init__(self, directory, policy=None):
        self.directory = Path(directory)
        self.path = self.directory / 'run_status.json'
        self.policy = policy or {}
        self._mutex = threading.RLock()

    def default(self):
        return {'schema_version': 1, 'running': False, 'phase': 'idle',
                'started_at': 0, 'finished_at': 0, 'ok': None, 'collect_ok': None,
                'source_mode': self.policy.get('mode', 'reuse_readonly'),
                'source_host': self.policy.get('source_host'),
                'source_reason': self.policy.get('source_reason'),
                'source_time': None, 'source_age_seconds': None, 'freshness': 'unknown',
                'device_count': None, 'zero_devices_verified': False,
                'collect': self.policy.get('mode') == 'local_collect',
                'collection_evidence': None, 'report_time': None,
                'error_code': 'NOT_RUN', 'error': '本进程尚无完成的审计任务', 'msg': '尚未运行',
                'run_id': None, 'trigger': None, 'results': [], 'last_success': None}

    def read(self):
        with self._mutex:
            try:
                with self.path.open(encoding='utf-8') as stream:
                    state = json.load(stream)
                return state if isinstance(state, dict) else self.default()
            except (OSError, ValueError):
                return self.default()

    def write(self, state):
        with self._mutex:
            atomic_json(self.path, state)

    def update(self, **values):
        with self._mutex:
            state = self.read()
            state.update(values)
            self.write(state)
            return state

    def finish(self, ok, code=None, message='', **values):
        state = self.read()
        state.update(values)
        state.update(running=False, phase='complete' if ok else 'failed', ok=bool(ok),
                     finished_at=time.time(), error_code=code, error=None if ok else message,
                     msg=message or ('审计完成' if ok else '审计失败'))
        if ok:
            state['last_success'] = {k: copy.deepcopy(state.get(k)) for k in
                                     ('run_id', 'finished_at', 'source_time', 'report_time', 'device_count', 'results')}
        self.write(state)
        self.directory.mkdir(parents=True, exist_ok=True)
        # A compact, non-PII cycle ledger is durable across restarts.
        fd = os.open(str(self.directory / 'cycles.jsonl'), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps({k: state.get(k) for k in
                                    ('run_id', 'trigger', 'started_at', 'finished_at', 'ok', 'collect_ok',
                                     'source_time', 'source_age_seconds', 'freshness', 'device_count',
                                     'collection_evidence', 'report_time', 'error_code', 'results')}, ensure_ascii=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        return state

    def public(self, now=None):
        state = self.read()
        now = time.time() if now is None else now
        max_age = min(600, int(self.policy.get('max_age_seconds', 600)))
        # Report validity describes its completion time, not the source's current age.
        # Recompute from durable evidence; never trust a stored report_freshness flag.
        state['report_freshness'] = 'unknown'
        if state.get('ok') is True and state.get('phase') == 'complete':
            try:
                finished = float(state['finished_at'])
                source = float(state['source_epoch'])
                age_at_completion = finished - source
                if not (math.isfinite(finished) and math.isfinite(source) and finished > 0):
                    raise ValueError('Invalid completion timestamps')
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
            else:
                skew = int(self.policy.get('max_clock_skew_seconds', 120))
                if state.get('freshness') == 'fresh' and -skew <= age_at_completion <= max_age:
                    state['report_freshness'] = 'fresh'
                else:
                    state['report_freshness'] = 'stale'
        if state.get('source_epoch') is not None:
            try:
                source = float(state['source_epoch'])
                if not math.isfinite(source):
                    raise ValueError('Invalid source timestamp')
            except (TypeError, ValueError, OverflowError):
                state.update(source_age_seconds=None, freshness='unknown', data_available=False)
            else:
                age = max(0, now - source)
                state['source_age_seconds'] = round(age, 3)
                if age > max_age:
                    state['freshness'] = 'stale'
                    state['data_available'] = False
        state.setdefault('data_available', state.get('freshness') == 'fresh' and state.get('ok') is True)
        return state


class Runner:
    def __init__(self, config, *, clock=None, lock_factory=None):
        self.config = config
        self._clock = clock or time.time
        self._lock_factory = lock_factory or FileLock
        self._schedule_mode = config.SCHEDULER_CONFIG.get('mode', 'interval')
        if self._schedule_mode not in ('interval', 'working_hours'):
            raise ValueError('Invalid scheduler mode')
        self._working_schedule = (WorkingHoursSchedule(config.SCHEDULER_CONFIG)
                                  if self._schedule_mode == 'working_hours' else None)
        self.store = StateStore(config.STATE_DIR, config.SOURCE_CONFIG)
        self.lock_path = Path(config.STATE_DIR) / 'audit.lock'
        self.schedule_state_path = Path(config.STATE_DIR) / 'schedule_state.json'
        self._mutex = threading.Lock()
        self._scheduler_thread = None
        self._stop = threading.Event()
        self.recover()

    def recover(self):
        lock = self._lock_factory(self.lock_path)
        if lock.acquire():
            try:
                state = self.store.read()
                if state.get('running'):
                    self.store.finish(False, 'INTERRUPTED', '上次任务进程已退出，需重试')
            finally:
                lock.release()

    def status(self):
        # A child survives a parent restart holding the inherited lock. No stale TTL deletion.
        self.recover()
        value = self.store.public(now=self._clock())
        value['schedule'] = self.schedule_status()
        from capabilities import capability_status
        value['capabilities'] = capability_status(self.config)
        return value

    def _last_schedule_slot(self):
        try:
            with self.schedule_state_path.open(encoding='utf-8') as stream:
                state = json.load(stream)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise ValueError('Schedule state is unreadable; refusing to replay slots') from exc
        if (not isinstance(state, dict) or state.get('schema_version') != 1
                or state.get('mode') != 'working_hours' or state.get('time_zone') != 'Asia/Shanghai'):
            raise ValueError('Invalid schedule state; refusing to replay slots')
        return self._working_schedule.validate_slot(state.get('last_triggered_slot'))

    def schedule_status(self):
        value = copy.deepcopy(self.config.SCHEDULER_CONFIG)
        value.setdefault('mode', self._schedule_mode)
        if self._working_schedule is not None:
            value.pop('reason', None)
            value.update(time_zone='Asia/Shanghai', hours=list(self._working_schedule.hours),
                         interval_seconds=3600, trigger_grace_seconds=self._working_schedule.grace_seconds,
                         next_run_at=None)
            try:
                last_slot = self._last_schedule_slot()
            except ValueError:
                value['error_code'] = 'SCHEDULE_STATE_INVALID'
            else:
                value['last_triggered_slot'] = last_slot
                if value.get('enabled'):
                    value['next_run_at'] = self._working_schedule.next_run_at(self._clock(), last_slot)
        return value

    def start(self, trigger='manual'):
        if trigger not in ('manual', 'schedule'):
            raise ValueError('Invalid trigger')
        with self._mutex:
            lock = self._lock_factory(self.lock_path)
            if not lock.acquire():
                return {'ok': False, 'accepted': False, 'running': True, 'error_code': 'BUSY',
                        'msg': '已有审计任务持有共享锁'}, 409
            handed_off = False
            try:
                now = self._clock()
                slot = None
                if trigger == 'schedule' and self._working_schedule is not None:
                    # Guard direct callers (including cycle_cli), not only the scheduler loop.
                    if not self.config.SCHEDULER_CONFIG.get('enabled'):
                        return {'ok': False, 'accepted': False, 'error_code': 'SCHEDULE_DISABLED',
                                'msg': '自动审计已禁用'}, 409
                    slot = self._working_schedule.due_slot(now)
                    if slot is None:
                        return {'ok': False, 'accepted': False, 'error_code': 'SCHEDULE_NOT_DUE',
                                'msg': '当前不在自动审计整点触发宽限内'}, 409
                    try:
                        last_slot = self._last_schedule_slot()
                    except ValueError:
                        return {'ok': False, 'accepted': False, 'error_code': 'SCHEDULE_STATE_INVALID',
                                'msg': '调度去重状态不可读，停止自动触发'}, 503
                    if last_slot is not None and slot <= last_slot:
                        return {'ok': False, 'accepted': False, 'error_code': 'SCHEDULE_DUPLICATE',
                                'msg': '该自动审计时隙已经触发'}, 409
                old = self.store.read()
                cooldown = int(self.config.WEB_CONFIG.get('run_cooldown_sec', 60))
                if trigger == 'manual' and now - float(old.get('started_at') or 0) < cooldown:
                    return {'ok': False, 'accepted': False, 'error_code': 'COOLDOWN',
                            'msg': '触发过于频繁，请稍后重试'}, 429
                run_id = uuid.uuid4().hex
                if slot is not None:
                    # Persist BEFORE launch, under audit.lock: a restart never repeats a claim.
                    # Conservative at-most-once: a crash/start failure after this point consumes it.
                    try:
                        atomic_json(self.schedule_state_path, {
                            'schema_version': 1, 'mode': 'working_hours', 'time_zone': 'Asia/Shanghai',
                            'last_triggered_slot': slot, 'triggered_at': now, 'run_id': run_id,
                        })
                    except OSError:
                        return {'ok': False, 'accepted': False, 'error_code': 'SCHEDULE_STATE_WRITE_FAILED',
                                'msg': '无法保存调度去重状态，未启动自动审计'}, 503
                state = self.store.default()
                state.update(running=True, phase='collecting' if self.config.SOURCE_CONFIG.get('mode') == 'local_collect' else 'validating',
                             started_at=now, finished_at=0, run_id=run_id, trigger=trigger, error_code=None,
                             error=None, msg='校验源数据后执行审计', last_success=old.get('last_success'))
                if slot is not None:
                    state['schedule_slot'] = slot
                try:
                    self.store.write(state)
                except OSError:
                    return {'ok': False, 'accepted': False, 'error_code': 'RUN_STATE_WRITE_FAILED',
                            'msg': '无法保存运行状态，未启动审计'}, 503
                cmd = [sys.executable, str(Path(__file__).with_name('run_cycle.py')), '--lock-fd', str(lock.fd), '--run-id', run_id]
                try:
                    self._launch(cmd, lock, run_id)
                except Exception:
                    try:
                        self.store.finish(False, 'START_FAILED', '审计子进程启动失败')
                    except OSError:
                        pass  # Keep the durable claim even if failure reporting cannot be saved.
                    return {'ok': False, 'accepted': False, 'error_code': 'START_FAILED',
                            'msg': '审计子进程启动失败'}, 503
                handed_off = True
                return {'ok': True, 'accepted': True, 'collect': self.config.SOURCE_CONFIG.get('mode') == 'local_collect',
                        'source_mode': self.config.SOURCE_CONFIG.get('mode', 'reuse_readonly'), 'run_id': run_id,
                        'phase': state['phase'], 'msg': '已启动：只读源校验与审计' if self.config.SOURCE_CONFIG.get('mode') != 'local_collect' else '已启动：采集、校验与审计'}, 202
            finally:
                if not handed_off:
                    lock.release()

    def _launch(self, cmd, lock, run_id):
        if os.name != 'posix':
            raise RuntimeError('Production process supervisor requires Linux')
        proc = subprocess.Popen(cmd, pass_fds=(lock.fd,), start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # The supervisor retains the same lock until wait() has reaped the child.
        threading.Thread(target=self._monitor, args=(proc, lock, run_id), daemon=True).start()

    def _monitor(self, proc, lock, run_id):
        timeout = int(self.config.SCHEDULER_CONFIG['audit_timeout_seconds']) + 10
        try:
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)
                rc = -9
            state = self.store.read()
            if state.get('run_id') == run_id and state.get('running'):
                self.store.finish(False, 'JOB_TIMEOUT' if rc == -9 else 'JOB_CRASHED', '审计进程异常退出或超时，未宣告成功')
        finally:
            # Reap any leftover descendants even if the child handled its own deadline.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            lock.release()

    def start_scheduler(self):
        with self._mutex:
            if self._scheduler_thread is not None or not self.config.SCHEDULER_CONFIG['enabled']:
                return
            self._scheduler_thread = threading.Thread(target=self._schedule, daemon=True)
            self._scheduler_thread.start()

    def _scheduler_step(self):
        if self._working_schedule is not None:
            if not self.config.SCHEDULER_CONFIG.get('enabled'):
                return 30
            now = self._clock()
            if self._working_schedule.due_slot(now) is not None:
                self.start('schedule')
            try:
                last_slot = self._last_schedule_slot()
                next_run = self._working_schedule.next_run_at(self._clock(), last_slot)
            except ValueError:
                return 30
            # BUSY keeps the slot unclaimed; retry each second only during its grace.
            return min(30, max(1, datetime.fromisoformat(next_run).timestamp() - self._clock()))
        # Preserve the historical interval contract for callers without an explicit mode.
        interval = int(self.config.SCHEDULER_CONFIG['interval_seconds'])
        prior = self.store.read()
        due = float(prior.get('started_at') or 0) + interval
        if self._clock() >= due:
            self.start('schedule')
            due = self._clock() + interval
        return min(30, max(1, due - self._clock()))

    def _schedule(self):
        # Separate singleton prevents a second service replica scheduling duplicate cycles.
        scheduler_lock = self._lock_factory(Path(self.config.STATE_DIR) / 'scheduler.lock')
        if not scheduler_lock.acquire():
            return
        try:
            while not self._stop.is_set():
                self._stop.wait(self._scheduler_step())
        finally:
            scheduler_lock.release()


_runner = None
_runner_lock = threading.Lock()


def get_runner():
    global _runner
    with _runner_lock:
        if _runner is None:
            import runtime_config
            import config
            _runner = Runner(config)
        return _runner
