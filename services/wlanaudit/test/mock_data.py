# -*- coding: utf-8 -*-
"""
模拟数据生成器（测试用）
========================
生成模拟的MySQL无线设备数据和飞书授权白名单数据，
用于在没有真实数据库/飞书访问时验证全流程。

模拟数据覆盖以下场景：
- 合法授权的Win/macOS设备
- 非法接入的Win设备（端口445/3389开放，TTL=128）
- 非法接入的macOS设备（端口3283开放，Apple厂商）
- Linux设备（应被排除）
- Android手机（应被排除）
- 网络设备（应被排除）
- OS未知的设备（N/A，待复核）
"""

import os
import sys
import random

# 真实存在的OUI前缀（已验证mac_vendor_lookup能正确识别）
# Apple: F0:24:75 / 00:1F:F3 / DC:A4:CA / 3C:22:FB
# Intel: 00:13:02
# Dell: 00:14:22
# Samsung: 00:12:FB
# Huawei: 00:25:9E
# Cisco: 00:1B:54
# TP-Link: 50:C7:BF
OUI_PREFIXES = {
    "apple": ["F0:24:75", "00:1F:F3", "DC:A4:CA", "3C:22:FB"],
    "intel": ["00:13:02"],
    "dell": ["00:14:22"],
    "samsung": ["00:12:FB"],
    "huawei": ["00:25:9E"],
    "cisco": ["00:1B:54"],
    "tp_link": ["50:C7:BF"],
}


def _gen_mac(oui: str) -> str:
    """根据OUI前缀生成完整MAC"""
    suffix = ":".join(f"{random.randint(0,255):02X}" for _ in range(3))
    return f"{oui}:{suffix}"


def generate_mock_db_devices():
    """生成模拟的MySQL无线设备数据"""
    devices = []

    # === 合法授权设备（在飞书白名单中）===
    authorized_specs = [
        # (name, device_type, oui_key, essid, ap_name)
        ("张三-ThinkPad", "Windows 10", "intel", "Corp-WiFi", "AP-Floor3-01"),
        ("李四-MacBookPro", "Mac OS X", "apple", "Corp-WiFi", "AP-Floor3-01"),
        ("王五-Dell-Desktop", "Windows 11", "dell", "Corp-WiFi", "AP-Floor2-02"),
        ("赵六-iMac", "macOS", "apple", "Corp-WiFi", "AP-Floor4-03"),
    ]
    for i, (name, dtype, oui_key, essid, ap) in enumerate(authorized_specs):
        oui = random.choice(OUI_PREFIXES[oui_key])
        devices.append({
            "ip": f"10.1.1.{10+i}",
            "mac": _gen_mac(oui),
            "name": name,
            "ap_name": ap,
            "essid": essid,
            "device_type": dtype,
        })

    # === 非法接入设备（不在飞书白名单）===
    unauthorized_specs = [
        # 高危Win：445+3389开放，TTL=128，Intel厂商
        ("Unknown-PC-1", "Windows", "intel", "Corp-WiFi", "AP-Floor3-01", "critical"),
        # 高危Win：445开放，Dell厂商
        ("Unknown-PC-2", "Windows", "dell", "Corp-WiFi", "AP-Floor5-01", "critical"),
        # 中高Win：TTL=128但端口未开放，Intel厂商
        ("Unknown-PC-3", "", "intel", "Guest-WiFi", "AP-Floor1-01", "high"),
        # 高危macOS：3283开放，Apple厂商
        ("Unknown-Mac-1", "", "apple", "Corp-WiFi", "AP-Floor3-02", "critical"),
        # 中高macOS：62089开放，Apple厂商
        ("Unknown-Mac-2", "", "apple", "Guest-WiFi", "AP-Floor1-02", "critical"),
        # 中：N/A设备，TTL=64，未知厂商
        ("Unknown-Dev-1", "", "tp_link", "Corp-WiFi", "AP-Floor2-01", "medium"),
    ]
    for i, (name, dtype, oui_key, essid, ap, _) in enumerate(unauthorized_specs):
        oui = random.choice(OUI_PREFIXES[oui_key])
        devices.append({
            "ip": f"10.1.2.{20+i}",
            "mac": _gen_mac(oui),
            "name": name,
            "ap_name": ap,
            "essid": essid,
            "device_type": dtype,
        })

    # === 应被排除的设备（Linux/Android/网络设备）===
    excluded_specs = [
        ("Server-Ubuntu", "Linux", "intel", "Mgmt-WiFi", "AP-Floor6-01", "linux"),
        ("Server-CentOS", "CentOS", "intel", "Mgmt-WiFi", "AP-Floor6-02", "linux"),
        ("Pixel-Phone", "Android", "samsung", "Guest-WiFi", "AP-Floor1-03", "android"),
        ("Xiaomi-Phone", "Android", "huawei", "Guest-WiFi", "AP-Floor1-04", "android"),
        ("Cisco-AP", "", "cisco", "Mgmt-WiFi", "AP-Floor6-03", "network_device"),
        ("IoT-Camera", "", "tp_link", "IoT-WiFi", "AP-Floor7-01", "iot"),
    ]
    for i, (name, dtype, oui_key, essid, ap, _) in enumerate(excluded_specs):
        oui = random.choice(OUI_PREFIXES[oui_key])
        devices.append({
            "ip": f"10.1.3.{30+i}",
            "mac": _gen_mac(oui),
            "name": name,
            "ap_name": ap,
            "essid": essid,
            "device_type": dtype,
        })

    return devices


def generate_mock_authorized(db_devices=None):
    """
    生成模拟的飞书授权白名单
    必须复用db_devices的MAC，否则比对时会不匹配
    """
    if db_devices is None:
        db_devices = generate_mock_db_devices()
    authorized = []
    for d in db_devices[:4]:  # 前4个是合法的
        authorized.append({
            "mac": d["mac"],
            "name": d["name"],
            "owner": d["name"].split("-")[0],
        })
    return authorized


def generate_mock_csv(csv_path: str):
    """生成模拟的飞书CSV文件（供CSV模式测试）"""
    import csv
    authorized = generate_mock_authorized()
    os.makedirs(os.path.dirname(csv_path), exist_ok=True)
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["mac", "name", "owner"])
        for item in authorized:
            writer.writerow([item["mac"], item["name"], item["owner"]])
    print(f"已生成模拟CSV: {csv_path} ({len(authorized)} 条)")


def generate_mock_scan_results(db_devices):
    """
    生成mock的TTL和端口扫描结果（与db_devices对应）
    用于--test模式下完整验证OS识别引擎，不依赖真实网络
    """
    ttl_results = {}
    port_scan_results = {}

    # 根据设备name判定应该返回什么mock结果
    for d in db_devices:
        ip = d.get("ip", "")
        name = d.get("name", "")
        mac = d.get("mac", "")
        dtype = (d.get("device_type") or "").lower()

        # 默认不可达
        ttl_result = {"ip": ip, "reachable": False, "ttl": None, "os_hint": None, "raw_output": ""}
        port_result = {"ip": ip, "ports": {}, "open_ports": [], "os_hints": []}

        # === 合法授权设备：模拟正常响应 ===
        if name == "张三-ThinkPad":
            # Windows: TTL=128, 445开放
            ttl_result = {"ip": ip, "reachable": True, "ttl": 128,
                          "os_hint": {"os": "windows", "confidence": 85, "source": "ttl", "note": "TTL=128, Windows默认"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [445],
                           "ports": {445: {"state": "open", "port_info": {"os": "windows", "name": "SMB"}}},
                           "os_hints": [{"os": "windows", "confidence": 90, "source": "port_scan", "note": "端口445(SMB)开放"}]}
        elif name == "李四-MacBookPro":
            # macOS: TTL=64, 3283开放
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [3283],
                           "ports": {3283: {"state": "open", "port_info": {"os": "macos", "name": "ARD"}}},
                           "os_hints": [{"os": "macos", "confidence": 85, "source": "port_scan", "note": "端口3283(ARD)开放"}]}
        elif name == "王五-Dell-Desktop":
            # Windows: TTL=128, 3389开放
            ttl_result = {"ip": ip, "reachable": True, "ttl": 128,
                          "os_hint": {"os": "windows", "confidence": 85, "source": "ttl", "note": "TTL=128"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [3389],
                           "ports": {3389: {"state": "open", "port_info": {"os": "windows", "name": "RDP"}}},
                           "os_hints": [{"os": "windows", "confidence": 90, "source": "port_scan", "note": "端口3389(RDP)开放"}]}
        elif name == "赵六-iMac":
            # macOS: TTL=64, 62089开放
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [62089],
                           "ports": {62089: {"state": "open", "port_info": {"os": "macos", "name": "macOS-sync"}}},
                           "os_hints": [{"os": "macos", "confidence": 80, "source": "port_scan", "note": "端口62089(macOS-sync)开放"}]}

        # === 非法接入设备：模拟不同场景 ===
        elif name == "Unknown-PC-1":
            # 高危Win: 445+3389开放, TTL=128
            ttl_result = {"ip": ip, "reachable": True, "ttl": 128,
                          "os_hint": {"os": "windows", "confidence": 85, "source": "ttl", "note": "TTL=128"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [445, 3389],
                           "ports": {445: {"state": "open"}, 3389: {"state": "open"}},
                           "os_hints": [{"os": "windows", "confidence": 90, "source": "port_scan", "note": "端口445(SMB)开放, Windows强特征"}]}
        elif name == "Unknown-PC-2":
            # 高危Win: 445开放, TTL=128
            ttl_result = {"ip": ip, "reachable": True, "ttl": 128,
                          "os_hint": {"os": "windows", "confidence": 85, "source": "ttl", "note": "TTL=128"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [445],
                           "ports": {445: {"state": "open"}},
                           "os_hints": [{"os": "windows", "confidence": 90, "source": "port_scan", "note": "端口445开放"}]}
        elif name == "Unknown-PC-3":
            # 中高Win: TTL=128但端口全闭
            ttl_result = {"ip": ip, "reachable": True, "ttl": 128,
                          "os_hint": {"os": "windows", "confidence": 85, "source": "ttl", "note": "TTL=128"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [], "ports": {}, "os_hints": []}
        elif name == "Unknown-Mac-1":
            # 高危macOS: 3283开放, TTL=64
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [3283],
                           "ports": {3283: {"state": "open"}},
                           "os_hints": [{"os": "macos", "confidence": 85, "source": "port_scan", "note": "端口3283(ARD)开放"}]}
        elif name == "Unknown-Mac-2":
            # 高危macOS: 62089开放, TTL=64
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [62089],
                           "ports": {62089: {"state": "open"}},
                           "os_hints": [{"os": "macos", "confidence": 80, "source": "port_scan", "note": "端口62089开放"}]}
        elif name == "Unknown-Dev-1":
            # 中：N/A, TTL=64, 端口全闭, TP-Link厂商
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
            port_result = {"ip": ip, "open_ports": [], "ports": {}, "os_hints": []}

        # === 应被排除设备 ===
        elif "Server" in name and "Ubuntu" in name:
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
        elif "Server" in name and "CentOS" in name:
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
        elif "Phone" in name:
            # 手机: TTL=64, 无特征端口
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}
        elif "Cisco" in name or "AP" in name:
            ttl_result = {"ip": ip, "reachable": True, "ttl": 255,
                          "os_hint": {"os": "network_device", "confidence": 75, "source": "ttl", "note": "TTL=255"},
                          "raw_output": "mock"}
        elif "Camera" in name or "IoT" in name:
            ttl_result = {"ip": ip, "reachable": True, "ttl": 64,
                          "os_hint": {"os": "unix_like", "confidence": 70, "source": "ttl", "note": "TTL=64"},
                          "raw_output": "mock"}

        ttl_results[ip] = ttl_result
        port_scan_results[ip] = port_result

    return ttl_results, port_scan_results


if __name__ == "__main__":
    # 直接运行此文件可生成模拟CSV
    sample_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output", "samples")
    csv_path = os.path.join(sample_dir, "feishu_authorized.csv")
    generate_mock_csv(csv_path)

    # 打印模拟数据预览
    print("\n=== 模拟DB设备 ===")
    for d in generate_mock_db_devices():
        print(f"  {d['ip']:15s} {d['mac']:20s} {d['name']:20s} type={d['device_type']:12s} ssid={d['essid']}")
