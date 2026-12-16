# -*- coding: utf-8 -*-
"""
比对与非法判定模块 v2
======================
1. DB设备 MAC − 飞书授权 MAC = 候选非授权设备
2. 结合OS识别结果，按终端类型(手机/电脑/其他)过滤
3. 排除 phone(手机) / other(其他)
4. 保留 computer(电脑) / unknown(待复核) 进入最终告警
"""

import logging
import re
from typing import Dict, Any, List

logger = logging.getLogger(__name__)


def normalize_mac(mac: str) -> str:
    """
    MAC地址标准化：去除所有分隔符，统一大写，返回12位纯十六进制
    支持格式：
      28:a0:6b:f9:82:65  (冒号小写)
      28-A0-6B-F9-82-69  (连字符大写)
      da:ea:56:be:76:ec  (冒号小写)
      28A06BF98265        (无分隔符)
      28a0.6bf9.8265      (点分隔，Cisco风格)
    统一输出: 28A06BF98265 (12位大写无分隔符)
    """
    if not mac:
        return ""
    # 去除所有非字母数字字符，转大写
    clean = re.sub(r'[^0-9A-Fa-f]', '', mac).upper()
    # 验证长度（标准MAC=12位，可能有多字符或截断）
    if len(clean) != 12:
        # 尝试取前12位（容错）
        if len(clean) > 12:
            clean = clean[:12]
        else:
            logger.debug(f"MAC格式异常，长度{len(clean)}: {mac} -> {clean}")
            return clean  # 返回不完整的，至少不会匹配
    return clean


class Comparator:
    """设备比对与非法判定器 v2"""

    def __init__(self, exclude_terminal: list, target_terminal: list,
                 include_unknown: bool, risk_levels: dict):
        self.exclude_terminal = [t.lower() for t in exclude_terminal]
        self.target_terminal = [t.lower() for t in target_terminal]
        self.include_unknown = include_unknown
        self.risk_levels = risk_levels

    def compare(self,
                db_devices: List[Dict[str, Any]],
                authorized_devices: List[Dict[str, Any]],
                os_detect_results: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """
        比对并输出非授权设备分析结果
        :return: {
            "summary": {统计信息},
            "unauthorized": [非授权设备明细],
            "excluded": [被排除的设备],
            "authorized_in_db": [在DB中也找到的授权设备]
        }
        """
        # 1. 构建授权MAC集合（标准化后比对）
        authorized_macs = {}
        mac_format_stats = {"normalized": 0, "duplicate": 0}  # 调试统计
        for d in authorized_devices:
            raw_mac = d.get("mac") or ""
            mac = normalize_mac(raw_mac)
            if mac:
                if mac in authorized_macs:
                    mac_format_stats["duplicate"] += 1
                else:
                    authorized_macs[mac] = d
                    mac_format_stats["normalized"] += 1
        if mac_format_stats["duplicate"] > 0:
            logger.info(f"授权白名单MAC去重: {mac_format_stats['duplicate']}条重复MAC已合并")
        logger.info(f"授权MAC标准化: {len(authorized_macs)}条唯一MAC（来源{len(authorized_devices)}条记录）")

        # 2. 遍历DB设备，判断是否授权
        unauthorized = []
        excluded = []
        authorized_in_db = []
        stats = {
            "total_db": len(db_devices),
            "total_authorized": len(authorized_macs),
            "unauthorized_count": 0,
            "excluded_count": 0,
            "authorized_in_db_count": 0,
            "by_terminal": {},   # 按终端类型统计
            "by_os": {},         # 按OS统计
            "by_risk": {},
            "by_essid": {},
            "conflict_resolved_count": 0,  # 矛盾数据处理次数
        }

        for device in db_devices:
            mac = normalize_mac(device.get("mac") or "")
            ip = device.get("ip", "")
            key = ip or mac

            # 在授权列表中 → 合法
            if mac in authorized_macs:
                authorized_in_db.append({
                    "device": device,
                    "authorized_info": authorized_macs[mac],
                })
                stats["authorized_in_db_count"] += 1
                continue

            # 非授权设备，获取OS识别结果
            os_result = os_detect_results.get(key, {})
            final_os = os_result.get("final_os", "unknown").lower()
            terminal_type = os_result.get("terminal_type", "unknown").lower()
            confidence = os_result.get("final_confidence", 0)
            conflict_resolved = os_result.get("conflict_resolved", False)

            # 统计
            stats["by_terminal"][terminal_type] = stats["by_terminal"].get(terminal_type, 0) + 1
            stats["by_os"][final_os] = stats["by_os"].get(final_os, 0) + 1
            if conflict_resolved:
                stats["conflict_resolved_count"] += 1

            # 判定是否排除
            should_exclude = False
            exclude_reason = ""

            if terminal_type in self.exclude_terminal:
                should_exclude = True
                exclude_reason = f"终端类型={terminal_type}（手机/其他），在排除列表中"
            elif terminal_type == "unknown" and not self.include_unknown:
                should_exclude = True
                exclude_reason = "终端类型=unknown，配置不纳入"

            if should_exclude:
                excluded.append({
                    "device": device,
                    "os_result": os_result,
                    "exclude_reason": exclude_reason,
                })
                stats["excluded_count"] += 1
                continue

            # 非授权电脑设备，判定风险等级
            risk_level = self._assess_risk(terminal_type, confidence, os_result)
            stats["by_risk"][risk_level] = stats["by_risk"].get(risk_level, 0) + 1

            essid = device.get("essid", "未知")
            stats["by_essid"][essid] = stats["by_essid"].get(essid, 0) + 1

            unauthorized.append({
                "device": device,
                "os_result": os_result,
                "risk_level": risk_level,
                "risk_info": self.risk_levels.get(risk_level, {}),
            })
            stats["unauthorized_count"] += 1

        # 排序：按风险等级降序
        risk_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        unauthorized.sort(key=lambda x: risk_order.get(x["risk_level"], 99))

        logger.info(
            f"比对完成: DB共{stats['total_db']}台，授权{stats['total_authorized']}台，"
            f"非授权{stats['unauthorized_count']}台，排除{stats['excluded_count']}台，"
            f"矛盾处理{stats['conflict_resolved_count']}次"
        )

        return {
            "summary": stats,
            "unauthorized": unauthorized,
            "excluded": excluded,
            "authorized_in_db": authorized_in_db,
        }

    def _assess_risk(self, terminal_type: str, confidence: float,
                     os_result: Dict[str, Any]) -> str:
        """评估风险等级"""
        evidence = os_result.get("evidence", [])
        # 只有指向具体OS的端口证据才算数（all_closed 只是“无端口信息”，不能当端口证据）
        has_port_evidence = any(
            e.get("source") == "port_scan" and e.get("os") in ("windows", "macos", "ios")
            for e in evidence
        )
        # 只有指向明确OS的TTL证据才算数（unknown/network_device等无效证据不得抬高风险等级）
        has_ttl_evidence = any(
            e.get("source") == "ttl" and e.get("os") in ("windows", "unix_like")
            for e in evidence
        )
        conflict_resolved = os_result.get("conflict_resolved", False)

        # 电脑设备
        if terminal_type == "computer":
            if has_port_evidence and confidence >= 0.7:
                return "critical"
            elif confidence >= 0.5 or has_ttl_evidence:
                return "high"
            else:
                return "medium"

        # 未知终端（待复核）
        if terminal_type == "unknown":
            if conflict_resolved:
                return "low"  # 矛盾已处理，风险降低
            return "medium"

        return "low"

