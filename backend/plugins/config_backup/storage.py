"""Protected device backup files and approved per-vendor connection profiles."""
import json
import os
import re
import stat
import tempfile
from collections import Counter

FAMILIES = {
    'huawei': ('huawei', 'display current-configuration'),
    'aruba': ('aruba_os', 'show running-config'),
    'fortinet': ('fortinet', 'show full-configuration'),
}

def vendor_family(vendor):
    value = str(vendor or '').strip().lower()
    if value in ('', 'huawei', '华为'):
        return 'huawei'
    if 'aruba' in value:
        return 'aruba'
    if value in ('fortinet', 'fortigate', '飞塔'):
        return 'fortinet'
    return None


def connection_profile(ip, vendor, username, password, profile_path=''):
    """Never try a Huawei account on another vendor without explicit approval.

    Optional root-owned 0600 JSON: {"vendors": {"aruba": {"username": ...,
    "password": ..., "port": 22}}, "targets": {"IP": {same fields}}}.
    This is an existing-credential reference, not an automatic password search.
    """
    family = vendor_family(vendor)
    if family is None:
        return None, 'protocol: 未配置该厂商的只读备份协议'
    credentials = {'username': username, 'password': password, 'port': 22} if family == 'huawei' else {}
    target = {}
    if profile_path:
        try:
            fd = os.open(profile_path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'r', encoding='utf-8') as f:
                info = os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536:
                    raise ValueError('unsafe_profile')
                data = json.load(f)
            credentials.update(data.get('vendors', {}).get(family, {}))
            target = data.get('targets', {}).get(ip, {})
            credentials.update(target)
        except (OSError, ValueError, TypeError, AttributeError):
            return None, 'credentials: 备份凭据文件不可用或权限不安全（需root所有且0600）'
    if not credentials.get('username') or not credentials.get('password'):
        return None, 'credentials: 未配置该厂商获授权的SSH备份账号'
    try:
        port = int(credentials.get('port', 22))
        if not 1 <= port <= 65535:
            raise ValueError('invalid_port')
    except (TypeError, ValueError):
        return None, 'protocol: 备份SSH端口配置不合法'
    # Timeouts are opt-in per target. Healthy targets keep existing Netmiko defaults.
    # Only the eight individually validated Huawei targets receive overrides at deployment.
    options = {}
    try:
        for key, maximum in (('conn_timeout', 180), ('auth_timeout', 180),
                             ('banner_timeout', 180), ('read_timeout', 300)):
            if key in target:
                value = target[key]
                if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
                    raise ValueError('invalid_target_timeout')
                options[key] = value
    except (ValueError, TypeError):
        return None, 'protocol: 目标SSH超时配置不合法'
    driver, command = FAMILIES[family]
    return {'device_type': driver, 'command': command, 'username': credentials['username'],
            'password': credentials['password'], 'port': port, **options}, ''


def atomic_backup_write(directory, filename, content):
    """The file is 0600 from creation, including under a permissive process umask."""
    if not content or not content.strip():
        raise ValueError('empty_configuration')
    if re.search(r'^\s*(?:%\s*(?:Invalid|Error|Unrecognized)|Error:|Unrecognized command|Unknown command|Invalid input detected)', content, re.I | re.M):
        raise ValueError('device_rejected_read_command')
    if os.path.basename(filename) != filename:
        raise ValueError('unsafe_filename')
    os.makedirs(directory, mode=0o700, exist_ok=True)
    if os.path.islink(directory):
        raise OSError('unsafe_backup_directory')
    fd, temporary = tempfile.mkstemp(prefix='.backup-', dir=directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, os.path.join(directory, filename))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def error_class(message):
    value = str(message or '').lower()
    prefix = value.split(':', 1)[0]
    if prefix in ('authentication', 'connection', 'session', 'timeout', 'credentials', 'protocol', 'content', 'storage', 'unexpected'):
        return prefix
    if 'authenticat' in value:
        return 'authentication'
    if 'no existing session' in value:
        return 'session'
    if 'tcp connection' in value or 'refused' in value:
        return 'connection'
    if 'timeout' in value or 'timed out' in value:
        return 'timeout'
    return 'unexpected'


def batch_summary(total, success, failures):
    """Counts are safe for logs/status; device configuration and credentials are excluded."""
    failed = total - success
    return {'total': total, 'success': success, 'failed': failed,
            'status': 'partial_failure' if failed and success else 'failed' if failed else 'success',
            'failure_classes': dict(Counter(error_class(message) for message in failures))}
