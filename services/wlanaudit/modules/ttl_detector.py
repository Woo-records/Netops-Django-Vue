# -*- coding: utf-8 -*-
"""
TTL 探测模块
============
通过 ping 获取目标IP的TTL值，根据TTL推断操作系统：
- TTL≈128 → Windows
- TTL≈64  → Linux/macOS/iOS/Android
- TTL≈255 → 网络设备/Solaris

跨平台实现：
- Linux: 使用系统 ping 命令
- Windows: 使用系统 ping 命令（输出格式不同）
"""

import logging
import platform
import re
import subprocess
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# TTL匹配正则（兼容中英文、Windows/Linux输出）
_TTL_PATTERNS = [
    re.compile(r"ttl[=\s]+(\d+)", re.IGNORECASE),
    re.compile(r"ttl[=\s]+(\d+)", re.IGNORECASE),
    re.compile(r"(\d+)\s*bytes.*ttl[=\s]+(\d+)", re.IGNORECASE),
]


class TTLDetector:
    """TTL 探测器"""

    def __init__(self, ttl_config: dict):
        self.count = ttl_config.get("count", 2)
        self.timeout = ttl_config.get("timeout", 2)
        self.retries = ttl_config.get("retries", 1)

    def detect(self, ip: str) -> Dict[str, Any]:
        """
        探测目标IP的TTL
        :param ip: 目标IP
        :return: {
            "ip": "<目标IP>",
            "reachable": True/False,
            "ttl": 128,
            "os_hint": {"os": "windows", "confidence": 85, "source": "ttl", "note": "..."},
            "raw_output": "..."
        }
        """
        result = {
            "ip": ip,
            "reachable": False,
            "ttl": None,
            "os_hint": None,
            "raw_output": "",
        }

        if not ip:
            return result

        for attempt in range(self.retries + 1):
            try:
                output = self._ping(ip)
                result["raw_output"] = output
                ttl = self._parse_ttl(output)
                if ttl is not None:
                    result["reachable"] = True
                    result["ttl"] = ttl
                    result["os_hint"] = self._infer_os(ttl)
                    if result["os_hint"] is None:
                        logger.warning(f"IP {ip} TTL={ttl} 异常（不在64/128/255合理区间，疑似VPN隧道或异常路径），已丢弃该证据")
                    else:
                        logger.debug(f"IP {ip} TTL={ttl} -> {result['os_hint']['os']}")
                    return result
            except Exception as e:
                logger.debug(f"ping {ip} 第{attempt+1}次失败: {e}")
                continue

        logger.debug(f"IP {ip} 不可达或无法获取TTL")
        return result

    def _ping(self, ip: str) -> str:
        """执行系统 ping 命令"""
        is_windows = platform.system().lower() == "windows"

        if is_windows:
            # Windows: ping -n 2 -w 2000 192.0.2.5
            cmd = ["ping", "-n", str(self.count), "-w", str(self.timeout * 1000), ip]
        else:
            # Linux: ping -c 2 -W 2 192.0.2.5
            cmd = ["ping", "-c", str(self.count), "-W", str(self.timeout), ip]

        # 修改为文本输出，避免编码问题
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=self.timeout + 5,
            creationflags=subprocess.CREATE_NO_WINDOW if is_windows else 0,
        )
        # 尝试多种编码
        output = ""
        for encoding in ["utf-8", "gbk", "latin-1"]:
            try:
                output = result.stdout.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        return output

    @staticmethod
    def _parse_ttl(output: str) -> Optional[int]:
        """从ping输出中解析TTL值"""
        for pattern in _TTL_PATTERNS:
            match = pattern.search(output)
            if match:
                # 取最后一个捕获组（处理 bytes ttl=xxx 这种）
                groups = match.groups()
                ttl_str = groups[-1] if groups else None
                if ttl_str:
                    try:
                        return int(ttl_str)
                    except ValueError:
                        continue
        return None

    @staticmethod
    def _infer_os(ttl: int) -> Optional[Dict[str, Any]]:
        """根据TTL值推断OS；TTL不在任何合理区间时返回None（脏数据，不生成证据）"""
        # Windows: 128（经过1-3跳后为125-127）
        if 125 <= ttl <= 130:
            return {
                "os": "windows",
                "confidence": 85,
                "source": "ttl",
                "note": f"TTL={ttl}，Windows默认TTL=128",
            }
        # Linux/macOS/iOS/Android: 64（经过1-3跳后为61-63）
        if 55 <= ttl <= 70:
            return {
                "os": "unix_like",
                "confidence": 70,
                "source": "ttl",
                "note": f"TTL={ttl}，Linux/macOS/iOS/Android默认TTL=64",
            }
        # 网络设备/Solaris: 255
        if 245 <= ttl <= 255:
            return {
                "os": "network_device",
                "confidence": 75,
                "source": "ttl",
                "note": f"TTL={ttl}，网络设备或Solaris默认TTL=255",
            }
        # 其他值（如VPN隧道/异常路径导致TTL骤降）→ 视为脏数据，不产出证据
        return None


if __name__ == "__main__":
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from config import TTL_CONFIG
    logging.basicConfig(level=logging.DEBUG)

    detector = TTLDetector(TTL_CONFIG)
    # 测试本地
    test_ip = "127.0.0.1"
    result = detector.detect(test_ip)
    print(f"\n{test_ip}:")
    print(f"  reachable: {result['reachable']}")
    print(f"  ttl: {result['ttl']}")
    print(f"  os_hint: {result['os_hint']}")

