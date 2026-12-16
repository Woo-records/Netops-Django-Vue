"""Pure presentation and paging helpers for the authenticated wireless UI."""
import ast
from datetime import datetime
import re

SYSTEM_LABELS = {
    'windows': 'Windows', 'win': 'Windows', 'macos': 'macOS', 'mac os': 'macOS',
    'osx': 'macOS', 'linux': 'Linux', 'ios': 'iOS', 'android': 'Android',
    'unix_like': 'Unix 类', 'network_device': '网络设备', 'iot': '物联网设备',
    'computer_hint': '电脑（待确认）', 'unknown': '待确认',
}
PORT_SERVICES = {
    21: 'FTP', 22: 'SSH', 23: 'Telnet',
    25: 'SMTP', 53: 'DNS', 80: 'HTTP',
    88: 'Kerberos', 110: 'POP3', 135: 'RPC',
    137: 'NetBIOS', 138: 'NetBIOS', 139: 'NetBIOS',
    143: 'IMAP', 389: 'LDAP', 443: 'HTTPS',
    445: 'SMB', 465: 'SMTPS', 587: 'Submission',
    631: 'IPP', 993: 'IMAPS', 995: 'POP3S',
    1433: 'MSSQL', 1521: 'Oracle', 2049: 'NFS',
    2375: 'Docker', 3000: 'Node/Web', 3283: 'ARD',
    3306: 'MySQL', 3389: 'RDP', 5000: 'UPnP/Web',
    5432: 'PostgreSQL', 5900: 'VNC', 5985: 'WinRM',
    6379: 'Redis', 8000: 'HTTP-alt', 8080: 'HTTP-alt',
    8443: 'HTTPS-alt', 8888: 'HTTP-alt', 9000: 'HTTP-alt',
    9200: 'Elasticsearch', 27017: 'MongoDB', 62078: 'iOS 同步',
}
_OPEN_PORTS = re.compile(r'(?:端口扫描|port[_ ]?scan)\s+open\s*=\s*(\[[^\]\r\n]{0,2048}\])', re.I)
_DB_TYPE = re.compile(r"DB\s+device_type='([^'\r\n]{1,80})'", re.I)


def summarize_evidence(os_name, chain):
    """Summarize recorded evidence; never infer a port from an OS or TTL."""
    text = str(chain or '')[:20000]
    ports = set()
    for match in _OPEN_PORTS.finditer(text):
        try:
            values = ast.literal_eval(match.group(1))
        except (ValueError, SyntaxError, RecursionError):
            continue
        if (isinstance(values, list) and len(values) <= 256
                and all(type(value) is int and 1 <= value <= 65535 for value in values)):
            ports.update(values)
    points = []
    match = _DB_TYPE.search(text)
    if match:
        value = ''.join(c for c in match.group(1) if c.isprintable()).strip()
        if value.lower() not in ('none', 'n/a', 'unknown', ''):
            points.append('控制器类型：' + value[:40])
    if 'LAA' in text or '随机MAC' in text:
        points.append('随机 MAC，需结合其他证据复核')
    return {
        'system': SYSTEM_LABELS.get(str(os_name or '').strip().lower(), '待确认'),
        'ports': [{'port': value, 'service': PORT_SERVICES.get(value, '')} for value in sorted(ports)],
        'key_points': points[:2],
    }


def paginate_reports(reports, params):
    """Stable newest-first list supplied by the descriptor-safe report enumerator."""
    def positive(name, default, maximum=None):
        raw = params.get(name, default)
        text = str(raw)
        if len(text) > 9 or not re.fullmatch(r'[0-9]+', text):
            raise ValueError(name + ' 必须为正整数')
        value = int(text)
        if value < 1 or maximum is not None and value > maximum:
            raise ValueError(name + ' 超出允许范围')
        return value

    page = positive('page', 1)
    page_size = positive('page_size', 20, 100)
    date = str(params.get('date') or '').strip()
    if date:
        if re.fullmatch(r'[0-9]{8}', date):
            fmt = '%Y%m%d'
        elif re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', date):
            fmt = '%Y-%m-%d'
        else:
            raise ValueError('日期格式必须为 YYYY-MM-DD')
        try:
            date = datetime.strptime(date, fmt).strftime('%Y-%m-%d')
        except ValueError:
            raise ValueError('日期不存在') from None
    ext = str(params.get('ext') or '').strip().lower()
    if ext not in ('', 'html', 'pdf', 'csv'):
        raise ValueError('报告格式必须为 html、pdf 或 csv')
    dates = sorted({item['date'] for item in reports}, reverse=True)
    filtered = [item for item in reports if (not date or item['date'] == date)
                and (not ext or item['ext'] == ext)]
    total = len(filtered)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    start = (page - 1) * page_size
    return {'reports': filtered[start:start + page_size], 'dates': dates,
            'total': total, 'total_all': len(reports), 'page': page,
            'page_size': page_size, 'pages': pages}
