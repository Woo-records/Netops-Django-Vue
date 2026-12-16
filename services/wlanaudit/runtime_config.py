"""Small runtime overlay; retain production config.py and the existing environment mapping."""
import os
from pathlib import Path
import config

# The same mapping as the existing entrypoint also applies in supervised children.
config.DB_CONFIG.update({
    'host': os.getenv('DB_HOST', 'mysql'),
    'port': int(os.getenv('DB_PORT', '3306')),
    'user': os.getenv('DB_USER', 'netops'),
    'password': os.getenv('DB_PASSWORD', ''),
    'database': os.getenv('WLAN_DB_NAME', 'sys'),
})
config.DB_CONFIG['table'] = os.getenv('WLAN_DB_TABLE', config.DB_CONFIG.get('table', 'aruba_global_users'))
config.WEB_CONFIG['host'] = os.getenv('WLAN_HOST', '0.0.0.0')
config.WEB_CONFIG['port'] = int(os.getenv('WLAN_PORT', '8899'))
if os.getenv('WLAN_PASSWORD'):
    config.WEB_CONFIG['password'] = os.getenv('WLAN_PASSWORD')

# Per-service source overrides never change NetOps' global DB_HOST/DB_USER.
for env_key, field in (('WLAN_SOURCE_DB_HOST', 'host'), ('WLAN_SOURCE_DB_USER', 'user'),
                       ('WLAN_SOURCE_DB_PASSWORD', 'password'), ('WLAN_SOURCE_DB_NAME', 'database')):
    if env_key in os.environ:
        config.DB_CONFIG[field] = os.environ[env_key]
if 'WLAN_SOURCE_DB_PORT' in os.environ:
    config.DB_CONFIG['port'] = int(os.environ['WLAN_SOURCE_DB_PORT'])

# Preserve credentials and rules; external side effects remain off.
# TTL probing stays off. The port scan is what feeds the evidence chain, so it stays on
# unless a deployment explicitly opts out with WLAN_ENABLE_PORT_SCAN=false.
config.RUN_MODE['enable_ttl_detect'] = False
config.RUN_MODE['enable_port_scan'] = (os.getenv('WLAN_ENABLE_PORT_SCAN') or 'true').strip().lower() not in ('false', '0', 'no', 'off')
config.CONFIGURED_CAPABILITIES = {
    'ttl_enabled': bool(config.RUN_MODE.get('enable_ttl_detect')),
    'port_scan_enabled': bool(config.RUN_MODE.get('enable_port_scan')),
    'notifications_enabled': bool(config.SMTP_CONFIG.get('enabled')),
    'controller_apis_enabled': bool(config.ARUBA_CONFIG.get('enabled')),
}
# The cycle always uses --no-mail. Keep unrelated SMTP configuration unchanged.
# Read-only blacklist lookup and its existing background synchronization keep ARUBA_CONFIG.enabled.
# Writes stay off unless a deployment explicitly opts in.
config.CONTROLLER_WRITES_ENABLED = os.getenv('WLAN_CONTROLLER_WRITES', 'false').strip().lower() == 'true'

# Do not extend recent_minutes; reuse the independently confirmed destination only by explicit configuration.
window = min(600, int(config.DB_CONFIG.get('recent_minutes', 10)) * 60)
if window < 1:
    raise RuntimeError('Wireless source window is invalid')
if 'WLAN_COLLECT_ENABLED' in os.environ:
    config.COLLECT_CONFIG['enabled'] = os.environ['WLAN_COLLECT_ENABLED'].lower() == 'true'
config.SOURCE_CONFIG = {
    'mode': os.getenv('WLAN_SOURCE_MODE', 'local_collect' if config.COLLECT_CONFIG.get('enabled') else 'reuse_readonly'),
    'source_host': config.DB_CONFIG['host'],
    'source_reason': 'external_writer' if not config.COLLECT_CONFIG.get('enabled') else 'local_collector',
    'max_age_seconds': window,
    'max_clock_skew_seconds': 120,
    'max_rows': 50000,
    # Enable only after a writer and this receipt schema have been independently verified.
    'evidence': {'table': os.getenv('WLAN_EVIDENCE_TABLE', '').strip()},
}
if config.SOURCE_CONFIG['mode'] == 'controller_readonly':
    config.SOURCE_CONFIG.update(
        source_host=os.getenv('WLAN_CONTROLLER_HOST') or config.ARUBA_CONFIG.get('block_host') or config.ARUBA_CONFIG.get('host'),
        source_reason='controller_live_global_table',
    )
config.STATE_DIR = str(Path(config.OUTPUT_DIR) / 'state')
config.SCHEDULER_CONFIG = {
    'enabled': os.getenv('WLAN_SCHEDULE_ENABLED', 'false').lower() == 'true',
    # Explicit calendar mode; Runner's default remains legacy interval scheduling.
    'mode': os.getenv('WLAN_SCHEDULE_MODE', 'working_hours').strip().lower(),
    'time_zone': 'Asia/Shanghai',
    'hours': list(range(10, 19)),
    'interval_seconds': 3600,
    # Half-open [HH:00:00, HH:01:00); never backfill an older hour.
    'trigger_grace_seconds': 60,
    'audit_timeout_seconds': min(900, max(30, int(config.WEB_CONFIG.get('run_timeout_sec') or 900))),
}
# No credential, detection rule, output path, notification, or controller permission is replaced.
