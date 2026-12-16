"""Optional external timer entry; uses exactly the manual service lock and deadline."""
import json
import time
from lifecycle import get_runner


def main():
    runner = get_runner()
    result, code = runner.start('schedule')
    if not result.get('accepted'):
        print(json.dumps({'accepted': False, 'error_code': result.get('error_code')}))
        return 2
    run_id = result['run_id']
    while True:
        state = runner.store.read()
        if state.get('run_id') != run_id:
            return 3
        if not state.get('running'):
            print(json.dumps({k: state.get(k) for k in ('run_id', 'ok', 'collect_ok', 'freshness', 'device_count', 'error_code')}))
            return 0 if state.get('ok') is True else 1
        time.sleep(0.2)


if __name__ == '__main__':
    raise SystemExit(main())
