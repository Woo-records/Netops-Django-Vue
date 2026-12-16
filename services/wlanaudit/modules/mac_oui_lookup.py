
# -*- coding: utf-8 -*-
"""
MAC OUI 厂商识别模块
====================
基于 IEEE OUI 数据库，根据MAC前缀（前3字节）识别设备厂商，
并映射到可能的操作系统倾向。

数据来源：
- 使用 mac-vendor-lookup 库（内置OUI数据库，首次使用时自动下载更新）
- 厂商到OS的映射规则在 config.OS_DETECTION_WEIGHTS.oui_vendor_rules 中定义
"""

import logging
import os
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# 延迟加载，避免首次启动慢
_mac_lookup = None


def _get_mac_lookup():
    """懒加载 MacLookup 实例"""
    global _mac_lookup
    if _mac_lookup is None:
        try:
            from mac_vendor_lookup import MacLookup
            _mac_lookup = MacLookup()
            # 新版本(0.1.x)内置OUI数据，load()加载内置数据
            # 旧版本需要download()下载，但0.1.15已移除download
            try:
                _mac_lookup.load()
            except Exception as e:
                logger.debug(f"MacLookup.load() 失败({e})，尝试直接使用（新版库内置数据）")
                # 新版库即使不load也能直接lookup
                try:
                    _mac_lookup.lookup("00:00:00:00:00:00")
                except Exception:
                    logger.warning(f"MAC OUI 查询不可用: {e}")
                    _mac_lookup = False
        except ImportError:
            logger.error("未安装 mac-vendor-lookup 库，请 pip install mac-vendor-lookup")
            raise
        except Exception as e:
            logger.warning(f"OUI数据库加载失败，MAC厂商识别将不可用: {e}")
            _mac_lookup = False  # 标记为不可用
    return _mac_lookup


class MACOUILookup:
    """MAC 厂商识别器"""

    def __init__(self, vendor_rules: dict):
        """
        :param vendor_rules: 厂商匹配规则，结构见 config.OS_DETECTION_WEIGHTS.oui_vendor_rules
        """
        self.vendor_rules = vendor_rules

    def lookup(self, mac: str) -> Dict[str, Any]:
        """
        查询MAC地址的厂商信息并推断OS倾向
        :param mac: MAC地址，如 "AA:BB:CC:DD:EE:FF"
        :return: {
            "mac": "AA:BB:CC:DD:EE:FF",
            "oui": "AA:BB:CC",
            "vendor": "Apple, Inc.",
            "os_hints": [{"os": "macos", "confidence": 60, "source": "mac_oui", "note": "..."}],
            "available": True/False
        }
        """
        result = {
            "mac": mac,
            "oui": mac[:8].upper() if mac else "",
            "vendor": "",
            "os_hints": [],
            "available": False,
        }

        if not mac or len(mac) < 8:
            return result

        # LAA 随机MAC（iOS14+/Android10+私有Wi-Fi地址）直接跳过OUI查询
        # LAA MAC第一字节bit1=1（如 02/06/0A/0E/12...），查不到注册厂商是正常的
        mac_type = self._detect_mac_type(mac)
        if mac_type == "LAA":
            result["vendor"] = "(LAA随机MAC,无注册厂商)"
            result["os_hints"] = [{
                "os": "unknown",
                "confidence": 10,
                "source": "mac_oui",
                "note": "LAA随机MAC(iOS14+/Android10+私有地址)，OUI不可靠，跳过查询",
            }]
            logger.debug(f"MAC {mac} 是LAA随机地址，跳过OUI查询")
            return result

        lookup = _get_mac_lookup()
        if not lookup:
            return result

        try:
            vendor = lookup.lookup(mac)
            result["vendor"] = vendor or ""
            result["available"] = bool(vendor)
        except Exception as e:
            # UAA MAC查不到可能是OUI数据库未收录，不报错只debug
            logger.debug(f"MAC {mac} (UAA) 厂商未收录: {e}")
            result["vendor"] = "(未收录)"
            result["os_hints"] = [{
                "os": "unknown",
                "confidence": 20,
                "source": "mac_oui",
                "note": f"UAA MAC但OUI数据库未收录，OS未知",
            }]
            return result

        # 根据厂商名推断OS倾向
        hints = self._infer_os_from_vendor(vendor)
        result["os_hints"] = hints
        return result

    @staticmethod
    def _detect_mac_type(mac: str) -> str:
        """检测MAC类型：UAA(全局唯一,可查OUI) / LAA(本地随机,iOS14+私有地址)"""
        if not mac or len(mac) < 2:
            return "UAA"
        try:
            first_byte = int(mac.split(":")[0], 16)
            # bit 1 (0x02位) = 1 → LAA本地管理地址
            if first_byte & 0x02:
                return "LAA"
            return "UAA"
        except (ValueError, IndexError):
            return "UAA"

    def _infer_os_from_vendor(self, vendor: str) -> list:
        """
        根据厂商名匹配OS倾向规则
        规则优先级：macos > windows > mobile > network_device
        （因为Apple厂商最明确，手机厂商其次，PC厂商范围较广）
        """
        if not vendor:
            return []

        hints = []
        rules = self.vendor_rules

        # macOS 倾向（Apple最明确）
        for keyword in rules.get("macos_likely", []):
            if keyword.lower() in vendor.lower():
                hints.append({
                    "os": "macos",
                    "confidence": 65,
                    "source": "mac_oui",
                    "note": f"厂商含 '{keyword}'，倾向macOS/iOS",
                })
                break  # Apple厂商确定后不再继续

        # 如果已经是Apple，不再判断Windows倾向
        if any(h["os"] == "macos" for h in hints):
            return hints

        # Windows 倾向（PC厂商）
        for keyword in rules.get("windows_likely", []):
            if keyword.lower() in vendor.lower():
                hints.append({
                    "os": "windows",
                    "confidence": 55,
                    "source": "mac_oui",
                    "note": f"厂商含 '{keyword}'，倾向Windows PC",
                })
                break

        # 手机倾向
        for keyword in rules.get("mobile_likely", []):
            if keyword.lower() in vendor.lower():
                hints.append({
                    "os": "mobile",
                    "confidence": 60,
                    "source": "mac_oui",
                    "note": f"厂商含 '{keyword}'，倾向手机/平板",
                })
                break

        # 网络设备倾向
        for keyword in rules.get("network_device", []):
            if keyword.lower() in vendor.lower():
                hints.append({
                    "os": "network_device",
                    "confidence": 70,
                    "source": "mac_oui",
                    "note": f"厂商含 '{keyword}'，倾向网络设备",
                })
                break

        # 未匹配任何规则，给出N/A
        if not hints:
            hints.append({
                "os": "unknown",
                "confidence": 30,
                "source": "mac_oui",
                "note": f"厂商 '{vendor}' 未匹配已知规则，OS未知",
            })

        return hints


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from config import OS_DETECTION_WEIGHTS
    logging.basicConfig(level=logging.INFO)

    lookup = MACOUILookup(OS_DETECTION_WEIGHTS["oui_vendor_rules"])

    # 测试几个典型MAC
    test_macs = [
        "00:1B:44:11:3A:B7",  # Dell
        "AC:DE:48:00:11:22",  # Apple
        "FC:FB:FB:01:23:45",  # 测试
    ]
    for mac in test_macs:
        result = lookup.lookup(mac)
        print(f"\n{mac}:")
        print(f"  vendor: {result['vendor']}")
        for hint in result["os_hints"]:
            print(f"  hint: {hint['os']} ({hint['confidence']}%) - {hint['note']}")

