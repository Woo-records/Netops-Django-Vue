# -*- coding: utf-8 -*-
"""
端口扫描模块
============
使用 socket 实现轻量级TCP端口扫描，无需依赖 nmap 二进制。
针对每个端口判断 open/closed/filtered。

扫描特征端口（可配置）：
- 445, 139  → Windows SMB/NetBIOS
- 3389      → Windows RDP
- 5900      → VNC (macOS屏幕共享)
- 3283, 62089 → macOS ARD/同步
"""

import logging
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, List

logger = logging.getLogger(__name__)


class PortScanner:
    """TCP 端口扫描器"""

    def __init__(self, port_config: dict):
        self.ports = port_config["ports"]
        self.timeout = port_config.get("timeout", 1.5)
        self.max_workers = port_config.get("max_workers", 50)

    def scan_one(self, ip: str, port: int) -> Dict[str, Any]:
        """
        扫描单个端口
        :return: {"ip": ..., "port": ..., "state": "open"/"closed", ...}
        """
        result = {
            "ip": ip,
            "port": port,
            "state": "closed",
            "port_info": self.ports.get(port, {}),
        }
        try:
            # 最多尝试2次：单次connect可能因丢包/防火墙限流误判closed
            for _ in range(2):
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(self.timeout)
                err = sock.connect_ex((ip, port))
                sock.close()
                if err == 0:
                    result["state"] = "open"
                    break
        except socket.timeout:
            result["state"] = "filtered"
        except Exception as e:
            result["state"] = "error"
            result["error"] = str(e)
        return result

    def scan_device(self, ip: str) -> Dict[str, Any]:
        """
        扫描单个设备的所有特征端口
        :return: {
            "ip": ...,
            "ports": {port: {state, port_info}, ...},
            "open_ports": [445, 3389, ...],
            "os_hints": [{os, confidence, source, note}, ...]
        }
        """
        result = {
            "ip": ip,
            "ports": {},
            "open_ports": [],
            "os_hints": [],
        }

        if not ip:
            return result

        # 并发扫描所有端口
        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(self.ports))) as executor:
            futures = {executor.submit(self.scan_one, ip, port): port for port in self.ports}
            for future in as_completed(futures):
                port = futures[future]
                try:
                    r = future.result()
                    result["ports"][port] = {
                        "state": r["state"],
                        "port_info": r["port_info"],
                    }
                    if r["state"] == "open":
                        result["open_ports"].append(port)
                except Exception as e:
                    logger.debug(f"扫描 {ip}:{port} 异常: {e}")
                    result["ports"][port] = {"state": "error", "port_info": self.ports.get(port, {})}

        # 根据开放端口推断OS
        result["os_hints"] = self._infer_os_from_ports(result["open_ports"])
        return result

    def scan_batch(self, ips: List[str]) -> Dict[str, Dict[str, Any]]:
        """
        批量扫描多个设备
        :return: {ip: scan_result, ...}
        """
        results = {}
        if not ips:
            return results

        logger.info(f"开始端口扫描，共 {len(ips)} 台设备，每台 {len(self.ports)} 个端口")

        # 按设备并发
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(self.scan_device, ip): ip for ip in ips}
            for i, future in enumerate(as_completed(futures), 1):
                ip = futures[future]
                try:
                    results[ip] = future.result()
                except Exception as e:
                    logger.error(f"扫描设备 {ip} 失败: {e}")
                    results[ip] = {"ip": ip, "ports": {}, "open_ports": [], "os_hints": [], "error": str(e)}
                if i % 10 == 0:
                    logger.info(f"端口扫描进度: {i}/{len(ips)}")

        logger.info(f"端口扫描完成，{len(results)} 台设备")
        return results

    def _infer_os_from_ports(self, open_ports: List[int]) -> List[Dict[str, Any]]:
        """
        根据开放的端口列表推断OS
        分类：windows / macos / ios(phone) / unix_like
        """
        hints = []

        # === Windows 铁证：任一Win端口开放 ===
        win_port_ids = [135, 137, 138, 139, 445, 3389, 7680]
        win_open = [p for p in open_ports if p in win_port_ids]
        if win_open:
            # 取置信度最高的端口
            best = max(win_open, key=lambda p: self.ports.get(p, {}).get("confidence", 0))
            info = self.ports[best]
            win_count = len(win_open)
            # 多个Win端口开放 → 置信度加成
            conf = min(95, info.get("confidence", 85) + (win_count - 1) * 3)
            hints.append({
                "os": "windows",
                "confidence": conf,
                "source": "port_scan",
                "note": f"Win端口开放{win_count}个: {win_open}，最强证据{best}({info.get('name','')})",
            })

        # === macOS 强特征：3283/62089/5900/631/88 ===
        macos_port_ids = [3283, 62089, 5900, 631, 88]
        macos_open = [p for p in open_ports if p in macos_port_ids]
        if macos_open:
            best = max(macos_open, key=lambda p: self.ports.get(p, {}).get("confidence", 0))
            info = self.ports[best]
            mac_count = len(macos_open)
            conf = min(90, info.get("confidence", 80) + (mac_count - 1) * 3)
            hints.append({
                "os": "macos",
                "confidence": conf,
                "source": "port_scan",
                "note": f"macOS端口开放{mac_count}个: {macos_open}，最强证据{best}({info.get('name','')})",
            })

        # === iPhone特征：62078开放 ===
        if 62078 in open_ports:
            info = self.ports[62078]
            hints.append({
                "os": "ios",
                "confidence": info.get("confidence", 75),
                "source": "port_scan",
                "note": f"端口 62078({info.get('name','')}) 开放，{info.get('note','')}",
            })

        # === SSH 22开放：多平台弱信号（仅当无Win/macOS特征时）===
        if 22 in open_ports and not win_open and not macos_open:
            hints.append({
                "os": "unix_like",
                "confidence": 40,
                "source": "port_scan",
                "note": "端口 22(SSH) 开放，多平台弱信号",
            })

        # === 端口全关：辅助手机/移动设备判定 ===
        # 端口全关 + TTL=64 更可能是手机（手机防火墙严格，端口基本不开放）
        # 这个hint会被os_detector结合TTL综合判定
        if not open_ports:
            hints.append({
                "os": "all_closed",
                "confidence": 30,
                "source": "port_scan",
                "note": "所有特征端口均关闭，防火墙严格或移动设备",
            })

        return hints


if __name__ == "__main__":
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from config import PORT_SCAN_CONFIG
    logging.basicConfig(level=logging.INFO)

    scanner = PortScanner(PORT_SCAN_CONFIG)
    # 测试本地
    result = scanner.scan_device("127.0.0.1")
    print(f"\n127.0.0.1 扫描结果:")
    print(f"  open_ports: {result['open_ports']}")
    for port, info in result["ports"].items():
        print(f"  {port}: {info['state']}")
    print(f"  os_hints: {result['os_hints']}")

