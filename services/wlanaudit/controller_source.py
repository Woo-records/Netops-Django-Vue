"""Read a complete, current Aruba global table without changing controller or SQL data."""
from datetime import datetime
import ipaddress
import socket
import re
import xml.etree.ElementTree as ET

from source_gate import LOCAL_TZ, SourceError, normalize_mac, validate_snapshot

COMMAND = 'show global-user-table list'
REQUIRED_HEADERS = ('IP', 'MAC', 'Name', 'AP name', 'Essid', 'Type')
MAC = re.compile(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}\Z', re.ASCII)
TOTAL = re.compile(r'Total\s+entries\s*=\s*(\d+)\b', re.IGNORECASE)
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ROWS = 50000

# 终端真实地址只在内网网段里；DNS/管理地址池网段不算终端位置，可在配置中排除。
# 默认值同时写在 config.py，运行时可被那里的配置覆盖。
IP_ALLOWED_NETWORKS = ('10.0.0.0/8',)
IP_EXCLUDE_NETWORKS = ()


def _networks(values):
    parsed = []
    for value in values or ():
        try:
            parsed.append(ipaddress.ip_network(str(value).strip(), strict=False))
        except ValueError:
            raise SourceError('SOURCE_CONFIG', '设备地址网段配置无效') from None
    return parsed


def terminal_ip_policy():
    """Return (allowed, excluded) networks, preferring config.py when present."""
    allowed_values, excluded_values = IP_ALLOWED_NETWORKS, IP_EXCLUDE_NETWORKS
    try:
        import config as app_config
        allowed_values = getattr(app_config, 'IP_ALLOWED_NETWORKS', allowed_values)
        excluded_values = getattr(app_config, 'IP_EXCLUDE_NETWORKS', excluded_values)
    except Exception:
        pass
    return _networks(allowed_values), _networks(excluded_values)


def is_terminal_ip(address, allowed=None, excluded=None):
    """只有内网 10/8 地址视为终端位置，且排除 DNS/管理地址池网段。"""
    if address.version != 4:
        return False
    if allowed is None or excluded is None:
        allowed, excluded = terminal_ip_policy()
    if not any(address in network for network in allowed):
        return False
    return not any(address in network for network in excluded)


def parse_global_users(raw, db_config):
    """Reject partial/error tables; filter the exact SSID and prefer IPv4 per MAC."""
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > MAX_RESPONSE_BYTES:
        raise SourceError('CONTROLLER_RESPONSE_INVALID', '控制器用户表响应无效或超过上限')
    if '<!DOCTYPE' in raw.upper() or '<!ENTITY' in raw.upper():
        raise SourceError('CONTROLLER_RESPONSE_INVALID', '控制器用户表格式无效')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise SourceError('CONTROLLER_RESPONSE_INVALID', '控制器未返回完整的全局用户表') from None
    if root.tag != 're' or any(node.tag.upper() == 'ERROR' for node in root.iter()):
        raise SourceError('CONTROLLER_QUERY_FAILED', '控制器全局用户查询失败')
    tables = [node for node in root.iter('t') if node.get('tn') == 'Global Users']
    if len(tables) != 1:
        raise SourceError('CONTROLLER_TABLE_MISSING', '控制器缺少全局用户表，拒绝使用局部数据')
    table = tables[0]
    header_node = table.find('th')
    headers = [''.join(node.itertext()).strip() for node in header_node.findall('h')] if header_node is not None else []
    if len(set(headers)) != len(headers) or not all(key in headers for key in REQUIRED_HEADERS):
        raise SourceError('CONTROLLER_COLUMNS_INVALID', '控制器全局用户表字段不完整')
    rows = table.findall('r')
    totals = TOTAL.findall(' '.join(''.join(node.itertext()) for node in root.findall('data')))
    if len(totals) != 1 or int(totals[0]) != len(rows) or len(rows) > MAX_ROWS:
        raise SourceError('CONTROLLER_TABLE_INCOMPLETE', '控制器全局用户表条数不完整')
    ssid = str(db_config.get('essid_filter') or '').strip()
    if not ssid or ',' in ssid:
        raise SourceError('SOURCE_CONFIG', '控制器实时读取必须配置单一目标SSID')
    fields = db_config.get('fields', {})
    if not all(key in fields for key in ('ip', 'mac', 'name', 'ap_name', 'essid', 'device_type')):
        raise SourceError('SOURCE_CONFIG', '控制器用户字段映射不完整')
    allowed_networks, excluded_networks = terminal_ip_policy()
    devices, target_rows = {}, 0
    for node in rows:
        cells = [''.join(cell.itertext()).strip() for cell in node.findall('c')]
        if len(cells) != len(headers):
            raise SourceError('CONTROLLER_TABLE_INCOMPLETE', '控制器用户表包含不完整记录')
        row = dict(zip(headers, cells))
        if row['Essid'] != ssid:
            continue
        target_rows += 1
        mac = normalize_mac(row['MAC'])
        if not MAC.fullmatch(mac):
            raise SourceError('CONTROLLER_DEVICE_INVALID', '控制器目标用户表包含无效MAC')
        try:
            address = ipaddress.ip_address(row['IP'])
        except ValueError:
            raise SourceError('CONTROLLER_DEVICE_INVALID', '控制器目标用户表包含无效IP') from None
        # 同一 MAC 可能同时有公网 IP、IPv6 和多个 10.x 地址；只保留 10.x，
        # 并优先选择与 AP/控制器同站点（前两段一致）的那个地址。
        if not is_terminal_ip(address, allowed_networks, excluded_networks):
            continue
        octets = address.packed
        # 同站点地址（前两段与接入交换机一致）更能代表终端在此处的实际位置
        switch_value = str(row.get('Current switch') or '').strip()
        rank = 0
        if switch_value and len(octets) == 4:
            try:
                rank = 1 if octets[:2] == socket.inet_aton(switch_value)[:2] else 0
            except OSError:
                rank = 0
        previous = devices.get(mac)
        if previous and previous[0] >= rank:
            continue
        devices[mac] = (rank, {
            fields['ip']: str(address), fields['mac']: mac,
            fields['name']: row['Name'], fields['ap_name']: row['AP name'],
            fields['essid']: row['Essid'], fields['device_type']: row['Type'],
        })
    return [entry[1] for entry in devices.values()], {
        'total_rows': len(rows), 'target_rows': target_rows, 'device_count': len(devices), 'ssid': ssid,
    }


def read_controller_snapshot(db_config, policy, controller_config, client_factory=None, now=None):
    """A successful, complete live response is the collection receipt, including zero clients."""
    if client_factory is None:
        from modules.aruba_blocker import ArubaBlocker
        client_factory = ArubaBlocker
    host = str(policy.get('source_host') or '').strip()
    if not host or not controller_config.get('username') or not controller_config.get('password'):
        raise SourceError('CONTROLLER_UNCONFIGURED', '未配置控制器实时读取连接')
    cfg = dict(controller_config, host=host, timeout=20)
    clock = now or (lambda: datetime.now(LOCAL_TZ))
    started = clock()
    try:
        with client_factory(cfg) as client:
            raw = client.exec_cli(COMMAND)
    except Exception:
        # Controller exceptions may contain tokens or device records. Keep them private.
        raise SourceError('CONTROLLER_UNAVAILABLE', '控制器实时用户表读取失败，请稍后重试') from None
    completed = clock()
    if not 0 <= (completed - started).total_seconds() <= 120:
        raise SourceError('CONTROLLER_QUERY_TIMEOUT', '控制器实时读取超时，未使用旧数据')
    rows, counts = parse_global_users(raw, db_config)
    for row in rows:
        row[db_config['time_field']] = completed
    evidence = {'run_id': 'controller-' + completed.strftime('%Y%m%d%H%M%S%f'),
                'completed_at': completed, 'snapshot_time': completed,
                'device_count': len(rows), 'ssid': counts['ssid'], 'status': 'success'}
    snapshot = validate_snapshot(rows, {'source_now': completed, 'source_time': completed if rows else None},
                                 db_config, policy, evidence=evidence, app_now=completed)
    snapshot.public['collection_evidence'].update(kind='controller_global_table',
                                                 command=COMMAND, complete=True, **counts)
    return snapshot
