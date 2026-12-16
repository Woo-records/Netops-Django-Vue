"""Bounded SELECT-only source snapshots and explicit freshness/zero-device gates."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

LOCAL_TZ = timezone(timedelta(hours=8))
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z', re.ASCII)


class SourceError(RuntimeError):
    def __init__(self, code, message, public=None):
        super().__init__(message)
        self.code = code
        self.public = public or {}


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise SourceError('SOURCE_CONFIG', '源库表或字段名无效')
    return '`' + value + '`'


def aware(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            raise SourceError('SOURCE_TIME_INVALID', '源时间无法解析') from None
    if not isinstance(value, datetime):
        raise SourceError('SOURCE_TIME_INVALID', '源时间缺失或无法解析')
    return value.replace(tzinfo=LOCAL_TZ) if value.tzinfo is None else value.astimezone(LOCAL_TZ)


def normalize_mac(value):
    value = str(value or '').strip().upper().replace('-', ':').replace('.', '').replace(' ', '')
    return ':'.join(value[i:i + 2] for i in range(0, 12, 2)) if len(value) == 12 and ':' not in value else value


@dataclass
class Snapshot:
    devices: list
    public: dict


def validate_snapshot(rows, meta, db_config, policy, evidence=None, app_now=None):
    """Pure validation; a zero count needs a fresh successful receipt for this exact scope."""
    source_now = aware(meta['source_now'])
    app_now = aware(app_now or datetime.now(LOCAL_TZ))
    max_age = min(600, int(policy.get('max_age_seconds', 600)))
    if max_age < 1:
        raise SourceError('SOURCE_CONFIG', '新鲜度阈值无效')
    public = {'source_mode': policy.get('mode', 'reuse_readonly'),
              'source_host': policy.get('source_host'), 'source_reason': policy.get('source_reason'),
              'source_time': None,
              'source_age_seconds': None, 'freshness': 'unknown', 'device_count': 0,
              'zero_devices_verified': False,
              'collection_evidence': {'kind': 'source_rows', 'ok': None},
              'validated_at': app_now.isoformat()}
    if abs((app_now - source_now).total_seconds()) > int(policy.get('max_clock_skew_seconds', 120)):
        raise SourceError('SOURCE_CLOCK_SKEW', '源库与审计服务时钟偏差超限', public)
    source_time = aware(meta['source_time']) if meta.get('source_time') else None
    zero_verified = False
    if evidence is not None:
        try:
            receipt_time = aware(evidence['completed_at'])
            snapshot_time = aware(evidence['snapshot_time'])
            receipt_count = int(evidence['device_count'])
        except (KeyError, TypeError, ValueError):
            raise SourceError('SOURCE_EVIDENCE_INVALID', '采集成功证据字段不完整', public) from None
        valid_time = (0 <= (source_now - receipt_time).total_seconds() <= max_age and
                      0 <= (source_now - snapshot_time).total_seconds() <= max_age and
                      snapshot_time <= receipt_time)
        valid_scope = (evidence.get('ssid') == db_config.get('essid_filter')
                       and bool(str(evidence.get('run_id') or '').strip()))
        successful = str(evidence.get('status', '')).lower() == 'success'
        if not valid_time or not valid_scope or not successful or receipt_count < 0:
            raise SourceError('SOURCE_COLLECTION_FAILED', '最新采集证据失败、过期或范围不匹配', public)
        public['collection_evidence'] = {'kind': 'collector_receipt', 'ok': True,
                                        'run_id': str(evidence.get('run_id', ''))[:128],
                                        'completed_at': receipt_time.isoformat(),
                                        'snapshot_time': snapshot_time.isoformat(),
                                        'device_count': receipt_count}
        if source_time and source_time > snapshot_time:
            raise SourceError('SOURCE_EVIDENCE_MISMATCH', '源表晚于采集证据，拒绝混合批次', public)
        if receipt_count == 0:
            if source_time is not None and source_time >= snapshot_time:
                raise SourceError('SOURCE_EVIDENCE_MISMATCH', '零设备证据与同批次已有源行矛盾', public)
            # Old rows retained by KEEP_RUNS are not the current (proven empty) snapshot.
            rows = []
            source_time = snapshot_time
            zero_verified = True
        elif source_time != snapshot_time:
            raise SourceError('SOURCE_EVIDENCE_MISMATCH', '源表时间与采集成功证据不一致', public)
    if source_time is None:
        public['freshness'] = 'missing'
        raise SourceError('SOURCE_EMPTY_UNVERIFIED', '源表无设备且缺少成功采集证据', public)
    age = (source_now - source_time).total_seconds()
    public.update(source_time=source_time.isoformat(), source_age_seconds=round(age, 3),
                  source_epoch=source_time.timestamp())
    if age < -30:
        public['freshness'] = 'future'
        raise SourceError('SOURCE_FUTURE', '源数据时间异常地位于未来', public)
    if age > max_age:
        public['freshness'] = 'stale'
        raise SourceError('SOURCE_STALE', '源数据已过期，未生成新报告', public)
    public['freshness'] = 'fresh'
    if not rows and not zero_verified:
        raise SourceError('SOURCE_EMPTY_UNVERIFIED', '窗口为空且缺少成功采集证据', public)
    time_field = db_config['time_field']
    reverse = {value: key for key, value in db_config['fields'].items()}
    by_mac, no_mac = {}, []
    for row in rows:
        device = {reverse.get(k, k): v for k, v in row.items()}
        seen = aware(row.get(time_field))
        if seen > source_now + timedelta(seconds=30):
            raise SourceError('SOURCE_FUTURE', '窗口包含未来数据', public)
        if source_now - seen > timedelta(seconds=max_age):
            raise SourceError('SOURCE_STALE', '窗口包含过期数据', public)
        if evidence is not None and seen != source_time:
            # A collector receipt identifies a single completed snapshot.
            continue
        mac = normalize_mac(device.get('mac'))
        device['mac'] = mac
        if not mac:
            no_mac.append(device)
        elif mac not in by_mac or seen > aware(by_mac[mac][time_field]):
            by_mac[mac] = device
    devices = list(by_mac.values()) + no_mac
    if evidence is not None and int(evidence['device_count']) != len(devices):
        raise SourceError('SOURCE_EVIDENCE_MISMATCH', '采集证据设备数与快照不一致', public)
    if not devices and not zero_verified:
        raise SourceError('SOURCE_EMPTY_UNVERIFIED', '过滤后无设备且无成功采集证据', public)
    public['device_count'] = len(devices)
    public['zero_devices_verified'] = zero_verified
    return Snapshot(devices, public)


class ReadOnlySource:
    def __init__(self, db_config, policy, connect):
        self.db = db_config
        self.policy = policy
        self.connect = connect

    def read(self):
        cfg, policy = self.db, self.policy
        if not cfg.get('host') or not cfg.get('user') or not cfg.get('password'):
            raise SourceError('SOURCE_UNCONFIGURED', '未配置经过确认的只读源数据库连接')
        table = identifier(cfg.get('table'))
        tf = identifier(cfg.get('time_field'))
        fields = cfg.get('fields', {})
        required = ('ip', 'mac', 'name', 'ap_name', 'essid', 'device_type')
        if not all(k in fields for k in required):
            raise SourceError('SOURCE_CONFIG', '源字段映射不完整')
        for value in fields.values():
            identifier(value)
        max_age = min(600, int(policy.get('max_age_seconds', 600)), int(cfg.get('recent_minutes', 10)) * 60)
        if max_age < 1:
            raise SourceError('SOURCE_CONFIG', '源时间窗口无效')
        max_rows = min(100000, max(1, int(policy.get('max_rows', 50000))))
        ssids = [x.strip() for x in str(cfg.get('essid_filter', '')).split(',') if x.strip()]
        if not ssids:
            raise SourceError('SOURCE_CONFIG', '必须明确目标SSID，拒绝扩大范围')
        where = identifier(fields['essid']) + ' IN (' + ','.join(['%s'] * len(ssids)) + ')'
        columns = ','.join(identifier(x) for x in dict.fromkeys(list(fields.values()) + [cfg['time_field']]))
        conn = None
        try:
            conn = self.connect()
            with conn.cursor() as cur:
                # Session-only settings; no schema, grants or source rows are modified.
                cur.execute("SET SESSION time_zone = '+08:00'")
                cur.execute('SET SESSION TRANSACTION READ ONLY')
                cur.execute('SET SESSION MAX_EXECUTION_TIME=8000')
                cur.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
                cur.execute('SELECT NOW() AS source_now, MAX(' + tf + ') AS source_time FROM ' + table + ' WHERE ' + where, tuple(ssids))
                meta = cur.fetchone()
                if not meta or not meta.get('source_now'):
                    raise SourceError('SOURCE_TIME_INVALID', '源库未返回时间')
                evidence = None
                ec = policy.get('evidence') or {}
                if ec.get('table'):
                    if len(ssids) != 1:
                        raise SourceError('SOURCE_CONFIG', '零设备证据必须绑定单一SSID')
                    keys = ('run_id', 'completed_at', 'snapshot_time', 'status', 'device_count', 'ssid')
                    mapping = ec.get('fields', {k: k for k in keys})
                    ecols = ','.join(identifier(mapping[k]) + ' AS ' + identifier(k) for k in keys)
                    cur.execute('SELECT ' + ecols + ' FROM ' + identifier(ec['table']) + ' WHERE ' + identifier(mapping['ssid']) + '=%s ORDER BY ' + identifier(mapping['completed_at']) + ' DESC LIMIT 1', (ssids[0],))
                    evidence = cur.fetchone()
                    if not evidence:
                        raise SourceError('SOURCE_EVIDENCE_MISSING', '没有可核证的采集成功账本')
                cutoff = aware(meta['source_now']).replace(tzinfo=None) - timedelta(seconds=max_age)
                cur.execute('SELECT ' + columns + ' FROM ' + table + ' WHERE ' + where + ' AND ' + tf + '>=%s LIMIT %s', tuple(ssids) + (cutoff, max_rows + 1))
                rows = cur.fetchall()
                if len(rows) > max_rows:
                    raise SourceError('SOURCE_TOO_LARGE', '源窗口超过安全行数上限，未截断生成报告')
            # Rollback ends the consistent READ ONLY snapshot without a commit path.
            conn.rollback()
            return validate_snapshot(rows, meta, cfg, dict(policy, max_age_seconds=max_age), evidence)
        except SourceError:
            raise
        except Exception:
            raise SourceError('SOURCE_QUERY_FAILED', '只读源连接或查询失败，请检查受保护配置及权限') from None
        finally:
            if conn is not None:
                conn.close()
