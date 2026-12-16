"""Supervised audit child: validated snapshot -> no-mail audit -> complete report set."""
import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

import runtime_config
import config
from lifecycle import StateStore, atomic_json
from report_paths import report_path
from source_gate import SourceError


class CycleError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def validate_collector():
    mode = config.SOURCE_CONFIG.get('mode', 'reuse_readonly')
    collect = config.COLLECT_CONFIG
    if mode in ('reuse_readonly', 'controller_readonly'):
        if collect.get('enabled'):
            raise CycleError('SOURCE_CONFIG_CONFLICT', '复用只读源时不得同时启动重复采集器')
        return None
    if mode != 'local_collect' or not collect.get('enabled'):
        raise CycleError('COLLECTOR_DISABLED', '采集模式未启用或配置不完整')
    script = Path(str(collect.get('script') or ''))
    python = Path(str(collect.get('python') or ''))
    if not script.is_absolute() or not script.is_file() or script.is_symlink():
        raise CycleError('COLLECTOR_MISSING', '已启用的采集脚本不存在或路径不安全')
    if not python.is_absolute() or not python.is_file() or not os.access(python, os.X_OK):
        raise CycleError('COLLECTOR_PYTHON_MISSING', '采集解释器不存在或不可执行')
    return [str(python), str(script)] + [str(x) for x in collect.get('args', ['--once'])]


def collect_if_requested(store):
    if config.SOURCE_CONFIG.get('mode') == 'local_collect':
        # Missing configuration and missing paths are collection failures too.
        store.update(phase='collecting', collect=True, collect_ok=False, msg='正在校验和执行采集器')
    cmd = validate_collector()
    if cmd is None:
        store.update(collect=False, collect_ok=None)
        return
    timeout = min(300, max(1, int(config.COLLECT_CONFIG.get('timeout_sec', 300))))
    # Process group belongs to this cycle so the supervisor can terminate every descendant.
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, cwd=str(Path(cmd[1]).parent))
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            raise CycleError('COLLECT_TIMEOUT', '采集超时，未继续审计') from None
        except BaseException:
            # The cycle's SIGALRM also interrupts wait(); never leave its collector running.
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            raise
    except OSError:
        raise CycleError('COLLECT_START_FAILED', '采集器无法启动，未继续审计') from None
    if rc != 0:
        raise CycleError('COLLECT_FAILED', '采集器执行失败，未继续审计')
    store.update(collect_ok=True)


def publish_reports(paths, report_directory, expected_count, summary):
    required = ('html_path', 'csv_path', 'pdf_path')
    if not isinstance(summary, dict) or summary.get('total_db') != expected_count:
        raise CycleError('AUDIT_COUNT_MISMATCH', '审计设备数量与已验证快照不一致')
    if any(not paths.get(key) for key in required):
        raise CycleError('REPORT_INCOMPLETE', 'HTML、CSV或PDF未全部生成')
    entries, stems = [], set()
    for key in required:
        path = Path(paths[key])
        if not path.is_file() or path.is_symlink() or path.stat().st_size <= 0:
            raise CycleError('REPORT_INCOMPLETE', '报告文件为空或不安全')
        extension = key.split('_')[0].replace('html', 'html')
        if path.suffix != '.' + extension:
            raise CycleError('REPORT_INCOMPLETE', '报告类型与文件扩展名不符')
        report_path(path.parent, path.name)
        stems.add(path.stem)
        if key == 'pdf_path':
            with path.open('rb') as stream:
                if stream.read(5) != b'%PDF-':
                    raise CycleError('PDF_INVALID', 'PDF文件头无效')
        entries.append({'file': path.name, 'ext': extension, 'size': path.stat().st_size,
                        'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    if len(stems) != 1:
        raise CycleError('REPORT_TIME_MISMATCH', '报告格式之间时间不一致')
    root = Path(report_directory)
    root.mkdir(parents=True, exist_ok=True)
    # Only fully validated sets are published. The success state is committed afterwards.
    for key, entry in zip(required, entries):
        target = report_path(root, entry['file'], must_exist=False)
        if target.exists():
            raise CycleError('REPORT_COLLISION', '报告文件名冲突，拒绝覆盖历史报告')
    for key, entry in zip(required, entries):
        source = Path(paths[key])
        os.chmod(source, 0o600)
        os.replace(source, root / entry['file'])
    return entries


def run_cycle(store):
    original_report_directory = config.REPORT_DIR
    state = store.read()
    run_id = state['run_id']
    pending = Path(config.OUTPUT_DIR) / '.pending' / run_id
    pending.mkdir(parents=True, exist_ok=False)
    try:
        collect_if_requested(store)
        store.update(phase='validating', msg='校验只读源的一致性快照和采集时间')
        import modules.db_reader as db_reader
        reader = db_reader.MySQLReader(config.DB_CONFIG)
        snapshot = reader.fetch_snapshot()
        store.update(**snapshot.public, phase='auditing', msg='源数据已验证，正在审计')
        # All engine steps use this exact verified snapshot, not a second live-table query.
        db_reader.CYCLE_SNAPSHOT = snapshot
        config.REPORT_DIR = str(pending)
        sys.argv = ['main.py', '--no-mail']
        if not (config.RUN_MODE['enable_ttl_detect'] or config.RUN_MODE['enable_port_scan']):
            sys.argv.append('--skip-scan')
        from capabilities import require_capabilities
        require_capabilities(config)
        import main
        result, paths = main.main()
        if time.time() - snapshot.public['source_epoch'] > min(600, int(config.SOURCE_CONFIG.get('max_age_seconds', 600))):
            raise SourceError('SOURCE_STALE', '报告生成期间源数据已过期，未发布新报告', dict(snapshot.public, freshness='stale'))
        entries = publish_reports(paths, original_report_directory, len(snapshot.devices), result.get('summary'))
        stamp = entries[0]['file'][7:22]
        report_time = datetime.strptime(stamp, '%Y%m%d_%H%M%S').replace(tzinfo=timezone(timedelta(hours=8))).isoformat()
        receipt = dict(snapshot.public, run_id=run_id, report_time=report_time,
                       results=entries, summary=result['summary'])
        atomic_json(Path(config.STATE_DIR) / 'runs' / (run_id + '.json'), receipt)
        store.finish(True, message='审计完成，HTML/CSV/PDF已生成', report_time=report_time,
                     results=entries, summary=result['summary'])
        return 0
    except SourceError as exc:
        store.finish(False, exc.code, str(exc), **exc.public)
        return 2
    except CycleError as exc:
        store.finish(False, exc.code, str(exc))
        return 3
    except TimeoutError:
        store.finish(False, 'JOB_TIMEOUT', '审计执行超时，未宣告成功')
        return 4
    except Exception as exc:
        # Raw network/DB exceptions can embed usernames, tokens, or source records.
        code = 'PDF_REQUIRED' if type(exc).__name__ == 'PDFRequiredError' else 'AUDIT_FAILED'
        store.finish(False, code, '必需PDF生成失败' if code == 'PDF_REQUIRED' else '审计失败，未发布成功结果')
        return 5
    finally:
        config.REPORT_DIR = original_report_directory
        db_module = sys.modules.get('modules.db_reader')
        if db_module is not None:
            db_module.CYCLE_SNAPSHOT = None
        # Partial/failed output is not exposed through the report API.
        if pending.is_dir():
            shutil.rmtree(pending)


def _timeout(signum, frame):
    raise TimeoutError('Audit deadline exceeded')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--lock-fd', required=True, type=int)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    os.fstat(args.lock_fd)  # inherited descriptor holds the parent's flock through a restart
    store = StateStore(config.STATE_DIR, config.SOURCE_CONFIG)
    if store.read().get('run_id') != args.run_id:
        return 6
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(int(config.SCHEDULER_CONFIG['audit_timeout_seconds']))
    try:
        return run_cycle(store)
    finally:
        signal.alarm(0)
        os.close(args.lock_fd)


if __name__ == '__main__':
    sys.exit(main())
