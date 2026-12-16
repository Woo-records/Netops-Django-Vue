"""网络探测适配层。

原项目把 ping / arp / netmiko 的逻辑直接写在 celery task 里，且分别复制在
device_check、device_monitor、internet_line、port_search 四个模块中。
这里抽成独立适配层，任何模块调用同一份实现，换实现只改一处。

外部依赖（netmiko / ldap3）用惰性导入，未安装时只降级不报 500。
"""
import platform
import re
import shutil
import socket
import struct
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings

from core.exceptions import BizError

IS_WINDOWS = platform.system().lower().startswith("win")
PING_TIMEOUT = getattr(settings, "PING_TIMEOUT", 2)
# 每台设备发几个包：只要有 1 个回应就算在线。1 个包在无线漫游/瞬时拥塞时误判率明显，
# 默认 3 个包可以把「明明在线却报不可达」压下去（代价是离线设备多等几秒）
PING_COUNT = max(1, int(getattr(settings, "PING_COUNT", 3) or 3))
# 系统 ping 命令：slim 等精简镜像里常常没有，此时自动退到原生 ICMP 实现
PING_BIN = shutil.which("ping")

# 目标只允许 IP / 主机名（域名），其余一律拒绝：
# host 会进 ping 命令行参数与交换机 CLI（display arp | include {ip}），
# 形如 "-f"、"1.1.1.1 | include x" 的输入是参数/管道注入
TARGET_RE = re.compile(r"^[0-9A-Za-z._-]{1,253}$")


def _check_target(host):
    host = str(host or "").strip()
    if not host or not TARGET_RE.match(host):
        raise BizError(f"目标地址不合法：{host!r}")
    return host


def _icmp_checksum(data):
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


def _ping_raw(host, timeout=PING_TIMEOUT, count=PING_COUNT):
    """不依赖 ping 命令的原生 ICMP Echo（需要 root / CAP_NET_RAW）。

    python-slim 镜像默认没有 iputils-ping，之前所有探测都静默返回"不可达"。
    发 count 个包，任意一个收到回应即判在线（降低偶发丢包导致的误判）。
    """
    try:
        target = socket.gethostbyname(host)
    except OSError:
        return False, None

    payload = b"netops-icmp-probe"
    count = max(1, int(count or 1))
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP) as sock:
            for attempt in range(count):
                packet_id = int(time.time() * 1_000_000 + attempt) & 0xFFFF
                sequence = attempt + 1
                header = struct.pack("!BBHHH", 8, 0, 0, packet_id, sequence)
                checksum = _icmp_checksum(header + payload)
                packet = struct.pack("!BBHHH", 8, 0, checksum, packet_id, sequence) + payload

                started = time.time()
                sock.sendto(packet, (target, 0))
                deadline = started + timeout
                while True:
                    remain = deadline - time.time()
                    if remain <= 0:
                        break
                    sock.settimeout(remain)
                    try:
                        data, addr = sock.recvfrom(2048)
                    except socket.timeout:
                        break
                    if addr[0] != target or len(data) < 28:
                        continue
                    ihl = (data[0] & 0x0F) * 4      # IP 头长度（raw socket 会带 IP 头）
                    icmp_type, _code, _sum, rid, _seq = struct.unpack(
                        "!BBHHH", data[ihl:ihl + 8])
                    if icmp_type == 0 and rid == packet_id:   # 0 = Echo Reply
                        return True, round((time.time() - started) * 1000, 1)
            return False, None
    except (OSError, PermissionError):
        return False, None


def ping_host(host, timeout=PING_TIMEOUT, count=PING_COUNT):
    """返回 (是否可达, 时延毫秒|None)。跨平台，不依赖第三方库。

    优先用系统 ping（更快）；镜像里没有 ping 命令时用原生 ICMP 兜底。
    默认发 3 个包，只要有 1 个应答就算在线——单个包在无线漫游、瞬时拥塞时
    很容易丢，会把明明在线的设备判成不可达。
    """
    if not host:
        return False, None
    try:
        host = _check_target(host)
    except Exception:
        return False, None
    count = max(1, int(count or 1))
    if not PING_BIN and not IS_WINDOWS:
        return _ping_raw(host, timeout, count)
    if IS_WINDOWS:
        cmd = ["ping", "-n", str(count), "-w", str(timeout * 1000), host]
    else:
        cmd = ["ping", "-c", str(count), "-W", str(timeout), host]
    try:
        output = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=timeout * count + 2)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return _ping_raw(host, timeout, count)
    if output.returncode != 0:
        return False, None
    # 多个包里取最小时延，代表链路的真实最好水平
    values = [float(v) for v in re.findall(r"(?:time|时间)[=<]\s*(\d+(?:\.\d+)?)", output.stdout)]
    return True, min(values) if values else 0.0


def tcp_check(host, port=22, timeout=2):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ping_many(hosts, workers=32):
    """并发探测，避免原实现里 for 循环串行 ping 导致几十秒的接口耗时。"""
    result = {}
    if not hosts:
        return result

    def worker(host):
        try:
            return host, ping_host(host)
        except Exception:  # noqa: BLE001  单台异常不影响整批
            return host, (False, None)

    with ThreadPoolExecutor(max_workers=min(workers, max(len(hosts), 1))) as pool:
        for host, outcome in pool.map(worker, hosts):
            result[host] = outcome
    return result


def arp_lookup(ip, switch_ip, username=None, password=None):
    """在交换机上查 IP 对应的 MAC / 端口。

    未配置账号或未安装 netmiko 时返回 None，由调用方决定展示"未查到"。
    """
    username = username or getattr(settings, "NETMIKO_USERNAME", "")
    password = password or getattr(settings, "NETMIKO_PASSWORD", "")
    if not (switch_ip and username and password):
        return None
    try:
        from netmiko import ConnectHandler  # 惰性导入
    except ImportError:
        return None

    _check_target(ip)  # ip 拼进交换机 CLI，必须先过格式白名单
    command = f"display arp | include {ip}" if getattr(settings, "SWITCH_OS", "huawei") == "huawei" \
        else f"show ip arp {ip}"
    try:
        with ConnectHandler(
            device_type=getattr(settings, "SWITCH_DEVICE_TYPE", "huawei"),
            host=switch_ip,
            username=username,
            password=password,
            timeout=10,
        ) as conn:
            output = conn.send_command(command, read_timeout=15)
    except Exception:  # noqa: BLE001
        return None

    match = re.search(r"(\w{4}[-.]\w{4}[-.]\w{4})", output)
    if not match:
        return None
    mac = match.group(1).replace("-", ":").upper()
    return {"mac": mac, "raw": output.strip()}


def normalize_mac(mac):
    digits = re.sub(r"[^0-9A-Fa-f]", "", mac or "").upper()
    return ":".join(digits[i:i + 2] for i in range(0, len(digits), 2)) if len(digits) == 12 else ""


# ---------------------------------------------------------------------------
# SNMP：按 MAC 在交换机的 FDB 表里定位物理端口
# 对应原项目 app_port_search/task.py 的 celery_worker_port_search_for_mac：
#   FDB(1.3.6.1.2.1.17.4.3.1.1) -> dot1dTpFdbPort -> ifIndex -> ifName
# SnmpEngine 创建一次约 0.55s（实测），批量采集时必须复用：
# 按"线程/进程"各建一个（thread-local），同线程内顺序复用，跨线程互不干扰。
# ---------------------------------------------------------------------------
import threading  # noqa: E402

_SNMP_TLS = threading.local()


def _get_snmp_engine():
    from pysnmp.hlapi import SnmpEngine
    engine = getattr(_SNMP_TLS, "snmp_engine", None)
    if engine is None:
        engine = SnmpEngine()
        _SNMP_TLS.snmp_engine = engine
    return engine


def _snmp_walk(ip, community, oid, timeout=2, retries=1):
    """SNMP walk，返回 [(oid, value)]；失败返回空。"""
    try:
        from pysnmp.hlapi import (CommunityData, ContextData, ObjectIdentity,
                                  ObjectType, UdpTransportTarget, nextCmd)
    except ImportError:
        return []
    result = []
    try:
        for (error_indication, error_status, _error_index, var_binds) in nextCmd(
            _get_snmp_engine(),
            CommunityData(community, mpModel=1),
            UdpTransportTarget((ip, 161), timeout=timeout, retries=retries),
            ContextData(),
            ObjectType(ObjectIdentity(oid)),
            lexicographicMode=False,
        ):
            if error_indication or error_status:
                break
            for var_bind in var_binds:
                result.append((str(var_bind[0]), str(var_bind[1])))
    except Exception:  # noqa: BLE001
        pass
    return result


def _snmp_get(ip, community, oid, timeout=2, retries=1):
    """SNMP get 单个值，失败返回空串。"""
    try:
        from pysnmp.hlapi import (CommunityData, ContextData, ObjectIdentity,
                                  ObjectType, UdpTransportTarget, getCmd)
    except ImportError:
        return ""
    try:
        error_indication, error_status, _error_index, var_binds = next(
            getCmd(_get_snmp_engine(),
                   CommunityData(community, mpModel=1),
                   UdpTransportTarget((ip, 161), timeout=timeout, retries=retries),
                   ContextData(),
                   ObjectType(ObjectIdentity(oid)))
        )
        if not error_indication and not error_status:
            return str(var_binds[0][1])
    except Exception:  # noqa: BLE001
        pass
    return ""


def _match_fdb_suffix(fdb_rows, base_oid, target_mac):
    """在 dot1d FDB 地址表里找目标 MAC，返回 OID 后缀（再拿去查端口号）。"""
    for oid, value in fdb_rows:
        if _value_to_mac(value) != target_mac and _oid_suffix_to_mac(oid) != target_mac:
            continue
        return oid[len(base_oid):].lstrip(".")
    return ""


def _match_qbridge(fdb_rows, base_oid, target_mac):
    """在 Q-BRIDGE 端口表里找目标 MAC，返回 (后缀, 桥端口号)。

    这张表本身就是「MAC → 端口号」，索引是 vlan + mac，值就是端口号。
    """
    for oid, value in fdb_rows:
        if _value_to_mac(value) != target_mac and _oid_suffix_to_mac(oid) != target_mac:
            continue
        return oid[len(base_oid):].lstrip("."), str(value)
    return "", ""


def _value_to_mac(value):
    """把 SNMP 返回的 MAC 值转成 12 位小写十六进制。

    pysnmp 把 OctetString 渲染成 latin-1 字符串（\x00h\xeb...），
    直接做正则去非十六进制字符会得到垃圾串——必须按字节还原。
    """
    if isinstance(value, bytes):
        data = value
    else:
        text = str(value or "")
        try:
            data = text.encode("latin-1")
        except UnicodeEncodeError:
            data = text.encode("utf-8", "ignore")
    if len(data) == 6:
        return data.hex()
    digits = re.sub(r"[^0-9a-fA-F]", "", str(value or "")).lower()
    return digits if len(digits) == 12 else ""


def _oid_suffix_to_mac(oid):
    """FDB 表索引末尾 6 段十进制数就是 MAC（如 ...1.1.0.104.235.163.167.178）。"""
    parts = [part for part in str(oid or "").split(".") if part.isdigit()]
    if len(parts) < 6:
        return ""
    return "".join(f"{int(part):02x}" for part in parts[-6:])


def snmp_locate_mac(switch_ip, mac, community=None):
    """在交换机上按 MAC 定位物理端口。

    返回 {ip, port, hostname} 或 None。community 默认取 SNMP_COMMUNITY 配置。
    """
    community = community or getattr(settings, "SNMP_COMMUNITY", "")
    _check_target(switch_ip)
    target_mac = re.sub(r"[^0-9a-fA-F]", "", mac or "").lower()
    if len(target_mac) != 12:
        return None

    fdb_oid = "1.3.6.1.2.1.17.4.3.1.1"
    fdb_data = _snmp_walk(switch_ip, community, fdb_oid)
    suffix = _match_fdb_suffix(fdb_data, fdb_oid, target_mac)
    dot1d_port = ""
    if suffix:
        dot1d_port = _snmp_get(switch_ip, community, f"1.3.6.1.2.1.17.4.3.1.2.{suffix}")
    if not (dot1d_port and dot1d_port.isdigit()):
        # 华为多数端口在非 VLAN1，dot1d 表为空/查不到时改用 Q-BRIDGE 表
        qbridge = "1.3.6.1.2.1.17.7.1.2.2.1.2"
        _suffix, bridge_port = _match_qbridge(
            _snmp_walk(switch_ip, community, qbridge), qbridge, target_mac)
        if not bridge_port:
            return None
        dot1d_port = bridge_port
    if_index = _snmp_get(switch_ip, community, f"1.3.6.1.2.1.17.1.4.1.2.{dot1d_port}")
    final_index = if_index if (if_index and if_index.isdigit()) else dot1d_port
    if_name = _snmp_get(switch_ip, community, f"1.3.6.1.2.1.31.1.1.1.1.{final_index}")

    if not if_name:
        return None
    # 只认物理口，跳过 Eth-Trunk / Vlanif 等逻辑口
    if "Eth-Trunk" in if_name or "Vlanif" in if_name:
        return None
    if not any(key in if_name for key in ("GigabitEthernet", "GE", "Ethernet", "MEth", "Eth")):
        return None

    port = if_name.replace("GigabitEthernet", "GE")
    return {"ip": switch_ip, "port": port, "raw": if_name}
