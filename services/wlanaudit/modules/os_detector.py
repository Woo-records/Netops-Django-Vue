# -*- coding: utf-8 -*-
"""
OS 识别加权引擎 v2
===================
核心精准度模块。综合多维度证据，加权计算每个OS的置信度，输出最终判定。
最终输出终端类型：phone(手机) / computer(电脑) / other(其他) / unknown(待复核)

证据来源（按权重）：
1. port_scan      权重 0.90  - 端口特征最可靠（445/3389=Win铁证）
2. db_device_type 权重 0.90  - 数据库AC识别结果
3. ttl            权重 0.80  - TTL探测（128=Win明确）
4. hostname       权重 0.75  - hostname启发式（name含iPhone→手机）
5. mac_oui        权重 0.50  - MAC厂商（LAA随机MAC会失效，权重降低）

矛盾数据处理（减少误报）：
- 当hostname明确是手机(iPhone/iPad)但device_type是Windows时
  → AC控制器可能误识别（iPhone流量特征被误判为Win XP）
  → hostname优先，判定为手机

LAA随机MAC处理：
- iOS 14+/Android 10+ 默认启用"私有Wi-Fi地址"，MAC是随机的LAA
- LAA MAC查不到OUI厂商，但不影响其他维度的判定
- 系统会标注MAC类型，便于人工复核
"""

import logging
from typing import Dict, Any, List, Optional
from collections import defaultdict

logger = logging.getLogger(__name__)


class OSDetector:
    """OS 识别加权引擎 v2"""

    def __init__(self, weights_config: dict, terminal_type_map: dict = None):
        self.source_weights = weights_config["source_weights"]
        self.vendor_rules = weights_config.get("oui_vendor_rules", {})
        self.hostname_rules = weights_config.get("hostname_rules", {})
        self.terminal_type_map = terminal_type_map or {
            "ios": "phone", "android": "phone",
            "windows": "computer", "macos": "computer",
            "linux": "other", "network_device": "other", "iot": "other",
            "unknown": "unknown",
        }

    def detect(self,
               device: Dict[str, Any],
               mac_oui_result: Optional[Dict[str, Any]] = None,
               ttl_result: Optional[Dict[str, Any]] = None,
               port_scan_result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        综合多维度证据判定设备OS和终端类型
        :return: {
            "final_os": 具体OS,
            "final_confidence": 0.0-1.0,
            "terminal_type": "phone"/"computer"/"other"/"unknown",
            "is_computer": True/False,
            "mac_type": "UAA"/"LAA",  # MAC类型（LAA=随机地址）
            "evidence": [所有证据列表],
            "score_board": {os: total_score, ...},
            "judgment_chain": [判定过程说明],
            "conflict_resolved": True/False,  # 是否处理了矛盾数据
        }
        """
        evidence = []
        judgment_chain = []
        conflict_resolved = False

        # 0. 检测MAC类型（UAA/LAA）
        mac = device.get("mac", "")
        mac_type = self._detect_mac_type(mac)

        # 1. 收集 hostname 证据（新增）
        hostname = (device.get("name") or "").strip()
        hostname_hint = self._infer_from_hostname(hostname)
        if hostname_hint:
            evidence.append(hostname_hint)
            judgment_chain.append(
                f"hostname='{hostname}' → {hostname_hint['os']}({hostname_hint['confidence']}%) - {hostname_hint['note']}"
            )

        # 2. 收集数据库 device_type 证据
        db_type = (device.get("device_type") or "").strip().lower()
        db_evidence = None
        if db_type:
            db_evidence = self._parse_db_device_type(db_type)
            if db_evidence:
                evidence.append(db_evidence)
                judgment_chain.append(f"DB device_type='{db_type}' → {db_evidence['os']}({db_evidence['confidence']}%)")

        # ===== 矛盾数据处理（减少误报）=====
        # hostname明确是手机(iPhone/iPad)但device_type是Windows → AC误识别，hostname优先
        if hostname_hint and hostname_hint["os"] in ("ios", "android"):
            if db_evidence and db_evidence["os"] == "windows":
                # 矛盾！AC把手机误识别为Windows
                # 移除DB device_type的Windows证据，hostname优先
                evidence = [e for e in evidence if e is not db_evidence]
                # 增加一个矛盾处理说明
                conflict_note = {
                    "os": hostname_hint["os"],
                    "confidence": 80,
                    "source": "conflict_resolution",
                    "note": f"矛盾数据：hostname='{hostname}'是手机但DB type='{db_type}'是Windows，判定AC误识别，hostname优先→手机",
                }
                evidence.append(conflict_note)
                judgment_chain.append(
                    f"⚠ 矛盾处理：hostname='{hostname}'(手机) vs DB type='{db_type}'(Windows) → 判定AC误识别，hostname优先→{hostname_hint['os']}"
                )
                conflict_resolved = True

        # 3. 收集 MAC OUI 证据（LAA随机MAC时降低权重说明）
        if mac_oui_result and mac_oui_result.get("os_hints"):
            for hint in mac_oui_result["os_hints"]:
                # LAA随机MAC时，MAC OUI证据标注不可靠
                if mac_type == "LAA":
                    hint = dict(hint)
                    hint["note"] = f"[LAA随机MAC,OUI不可靠] {hint.get('note','')}"
                    hint["confidence"] = 10  # LAA时置信度极低
                evidence.append(hint)
                vendor = mac_oui_result.get("vendor", "") or "(LAA随机,查不到)"
                judgment_chain.append(
                    f"MAC OUI [{mac_type}] 厂商='{vendor}' → {hint['os']}({hint['confidence']}%)"
                )

        # 4. 收集 TTL 证据
        if ttl_result and ttl_result.get("os_hint"):
            hint = ttl_result["os_hint"]
            evidence.append(hint)
            judgment_chain.append(f"TTL={ttl_result.get('ttl')} → {hint['os']}({hint['confidence']}%)")

        # 5. 收集端口扫描证据
        if port_scan_result:
            open_ports = sorted(p for p in (port_scan_result.get("open_ports") or [])
                                if isinstance(p, int) and not isinstance(p, bool))
            hints = port_scan_result.get("os_hints") or []
            for hint in hints:
                evidence.append(hint)
                judgment_chain.append(
                    f"端口扫描 open={open_ports} → {hint['os']}({hint['confidence']}%)"
                )
            # 通用服务端口不指向具体 OS，但实际开放端口仍要写进证据链供报告展示
            if open_ports and not hints:
                judgment_chain.append(f"端口扫描 open={open_ports} → 仅记录开放端口（无OS特征）")

        # 6. 加权计算各OS总分
        score_board = self._compute_scores(evidence)

        # 7. 选出最终OS
        if not score_board:
            final_os = "unknown"
            final_confidence = 0.0
        else:
            refined_scores = self._refine_unix_like(score_board, mac_oui_result)
            final_os = max(refined_scores, key=refined_scores.get)
            final_confidence = min(refined_scores[final_os] / 100.0, 1.0)

        # 8. 映射终端类型
        terminal_type = self._os_to_terminal(final_os, evidence, mac_type)

        # 9. 判断是否为电脑设备
        is_computer = terminal_type == "computer"

        return {
            "final_os": final_os,
            "final_confidence": round(final_confidence, 3),
            "terminal_type": terminal_type,
            "is_computer": is_computer,
            "mac_type": mac_type,
            "evidence": evidence,
            "score_board": dict(score_board),
            "judgment_chain": judgment_chain,
            "conflict_resolved": conflict_resolved,
        }

    def _infer_from_hostname(self, hostname: str) -> Optional[Dict[str, Any]]:
        """根据hostname推断终端类型（解决AC误识别+iPhone LAA随机MAC）"""
        if not hostname:
            return None
        hostname_lower = hostname.lower()

        # 手机关键词（优先级最高）
        for keyword in self.hostname_rules.get("phone_keywords", []):
            if keyword in hostname_lower:
                # 区分iOS和Android
                if keyword in ("iphone", "ipad"):
                    os_name = "ios"
                    note = f"hostname含'{keyword}'，判定为iPhone/iPad(手机)"
                else:
                    os_name = "android"
                    note = f"hostname含'{keyword}'，判定为Android手机"
                return {
                    "os": os_name,
                    "confidence": 80,
                    "source": "hostname",
                    "note": note,
                }

        # 电脑关键词
        for keyword in self.hostname_rules.get("computer_keywords", []):
            if keyword in hostname_lower:
                return {
                    "os": "computer_hint",
                    "confidence": 55,
                    "source": "hostname",
                    "note": f"hostname含'{keyword}'，倾向电脑设备",
                }

        return None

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

    def _parse_db_device_type(self, db_type: str) -> Optional[Dict[str, Any]]:
        """解析数据库device_type字段为OS证据"""
        db_type = db_type.lower()
        mapping = {
            "windows": ("windows", 90), "win": ("windows", 90),
            "win10": ("windows", 90), "win11": ("windows", 90),
            "win 10": ("windows", 90), "win 11": ("windows", 90),
            "win xp": ("windows", 85), "win7": ("windows", 90), "win 7": ("windows", 90),
            "macos": ("macos", 90), "mac": ("macos", 90), "mac os": ("macos", 90),
            "mac os x": ("macos", 90), "osx": ("macos", 90),
            "linux": ("linux", 85), "ubuntu": ("linux", 85),
            "centos": ("linux", 85), "debian": ("linux", 85),
            "android": ("android", 85),
            "ios": ("ios", 85), "iphone": ("ios", 85), "ipad": ("ios", 85),
        }
        for key, (os, conf) in mapping.items():
            if key in db_type:
                return {
                    "os": os, "confidence": conf,
                    "source": "db_device_type", "note": f"DB device_type='{db_type}'",
                }
        return {
            "os": "unknown", "confidence": 30,
            "source": "db_device_type", "note": f"DB device_type='{db_type}' 未匹配已知规则",
        }

    def _compute_scores(self, evidence: List[Dict[str, Any]]) -> Dict[str, float]:
        """加权累加各OS的总分"""
        scores = defaultdict(float)
        for ev in evidence:
            source = ev.get("source", "")
            weight = self.source_weights.get(source, 0.5)
            confidence = ev.get("confidence", 0)
            os_name = ev.get("os", "unknown")
            # computer_hint 归入 windows（电脑倾向）
            if os_name == "computer_hint":
                os_name = "windows"
            # all_closed 不参与OS分数（端口全关只是辅助信号，不指向具体OS）
            if os_name == "all_closed":
                continue
            # service 只表示"有通用端口开放"，不指向具体OS，仅作展示证据
            if os_name == "service":
                continue
            scores[os_name] += confidence * weight
        return dict(scores)

    def _refine_unix_like(self, scores: Dict[str, float],
                          mac_oui_result: Optional[Dict[str, Any]]) -> Dict[str, float]:
        """细化 unix_like 分数为具体OS"""
        if "unix_like" not in scores:
            return scores
        unix_score = scores.pop("unix_like")
        vendor = (mac_oui_result or {}).get("vendor", "").lower()
        if any(k.lower() in vendor for k in self.vendor_rules.get("macos_likely", [])):
            scores["macos"] = scores.get("macos", 0) + unix_score
        elif any(k.lower() in vendor for k in self.vendor_rules.get("mobile_likely", [])):
            scores["android"] = scores.get("android", 0) + unix_score * 0.6
            scores["ios"] = scores.get("ios", 0) + unix_score * 0.4
        else:
            scores["linux"] = scores.get("linux", 0) + unix_score
        return scores

    def _os_to_terminal(self, os_name: str, evidence: list, mac_type: str) -> str:
        """
        将OS映射为终端类型（证据门槛策略）。
        
        核心目的：识别私人电脑接入，不漏报优先。
        
        两级判定策略：
        1. 确认电脑（computer）：有确凿电脑证据（端口/TTL/MAC/hostname任一）
        2. 疑似电脑（computer）：final_os=windows/macos 但只有DB device_type，
           无确凿证据 → 仍判为computer但置信度低（风险标medium待复核）
           理由：DB type=Win 10 说明AC认为它是Windows，虽可能误判但概率上有参考价值，
           漏报（私人电脑没被发现）比误报更严重
        3. 手机判定（phone）：hostname=iPhone/Android、端口62078开放、DB说iPhone/Android，
           或者“端口全关+TTL=64”且【无任何电脑线索】
        4. DB type 说是电脑(Win/macOS) → 优先判疑似电脑（先于第3条的静默兜底）
           原因：macOS 被 AC 误标为 Win 98/Win XP 且默认关闭全部特征端口，
           若让“静默即手机”优先会漏报私人 Mac
        5. 完全没有信息 → unknown排除
        
        确凿电脑特征证据（任一即确认computer）：
          1. 端口开放（445/139/3389=Win，3283/62089=macOS）
          2. TTL=128（Windows默认）
          3. MAC OUI 厂商是电脑厂商（Intel/Dell/HP/Lenovo等）
          4. hostname 含电脑关键词（PC/DESKTOP/WIN/LAPTOP等）
        DB device_type 单独不能确凿，但作为弱证据保留为疑似电脑
        """
        os_name = os_name.lower()

        # ===== 1. 手机证据优先检查（不管final_os是什么）=====
        has_phone_hostname = any(
            e.get("source") in ("hostname", "conflict_resolution")
            and e.get("os") in ("ios", "android")
            for e in evidence
        )
        has_port_phone = any(
            e.get("source") == "port_scan" and e.get("os") == "ios"
            for e in evidence
        )
        # DB type 明确是手机(iPhone/Android/iOS) → 直接判phone
        # AC对手机类型的识别相对可靠（基于DHCP fingerprint），且不会把电脑误判为手机
        has_db_phone = any(
            e.get("source") == "db_device_type"
            and e.get("os") in ("ios", "android")
            for e in evidence
        )
        if has_phone_hostname or has_port_phone or has_db_phone:
            return "phone"

        # ===== 2. 确凿电脑证据检查 =====
        has_ttl_computer = any(
            e.get("source") == "ttl" and e.get("os") == "windows"
            for e in evidence
        )
        has_port_computer = any(
            e.get("source") == "port_scan"
            and e.get("os") in ("windows", "macos")
            for e in evidence
        )
        has_mac_computer = any(
            e.get("source") == "mac_oui"
            and e.get("os") == "windows"
            for e in evidence
        )
        has_hostname_computer = any(
            e.get("source") == "hostname"
            and e.get("os") == "computer_hint"
            for e in evidence
        )
        has_solid_evidence = (
            has_ttl_computer or has_port_computer or has_mac_computer or has_hostname_computer
        )

        # ===== 3. DB type 明确是电脑(Win/macOS) → 疑似电脑保留（优先于“静默”猜测）=====
        # 关键：macOS 在 AC 里普遍识别不出来，常被误标为 Win 98 / Win XP（实测：MacBook
        # 主机名对应的 DB 类型大多为 None / N/A / Win 98）；而 macOS 默认关闭
        # 445/139/3389/5900/3283 全部特征端口、TTL=64，会命中第4条的“静默”规则。
        # 因此 DB 说是电脑时必须优先按“疑似电脑”处理，否则私人 Mac 被判成手机而漏报。
        has_db_computer = any(
            e.get("source") == "db_device_type"
            and e.get("os") in ("windows", "macos")
            for e in evidence
        )
        if has_db_computer:
            # DB type说是电脑 → 保留为computer（疑似，低置信标medium，人工复核）
            return "computer"

        # ===== 4. 确凿电脑证据 → 电脑（同样必须优先于“静默”猜测）=====
        # 主机名含 macbook/pc/desktop/laptop、TTL=128、Win/macOS 端口开放、MAC厂商是电脑厂商
        # 都足以证明是电脑；若让“端口全关+TTL=64”先判手机会把这类设备误排除
        if has_solid_evidence:
            return "computer"

        # ===== 5. 端口全关 + TTL=unix_like → 手机倾向（无任何电脑线索时兜底）=====
        # 仅用于静默的 iPhone/iPad 等移动设备；上面已有电脑证据时不会走到这里
        has_all_closed = any(
            e.get("source") == "port_scan" and e.get("os") == "all_closed"
            for e in evidence
        )
        has_ttl_unix = any(
            e.get("source") == "ttl" and e.get("os") == "unix_like"
            for e in evidence
        )
        if has_all_closed and has_ttl_unix:
            # DB已明确说是Linux/网络设备/IoT时，按原类型归类（不进手机桶），避免统计口径失真
            has_db_other = any(
                e.get("source") == "db_device_type"
                and e.get("os") in ("linux", "network_device", "iot")
                for e in evidence
            )
            if has_db_other:
                return "other"
            return "phone"

        # ===== 6. other/unknown → 保持 =====
        terminal = self.terminal_type_map.get(os_name, "unknown")
        return terminal

    def batch_detect(self, devices: List[Dict[str, Any]],
                     mac_oui_results: Dict[str, Dict[str, Any]],
                     ttl_results: Dict[str, Dict[str, Any]],
                     port_scan_results: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        """批量识别"""
        results = {}
        for device in devices:
            ip = device.get("ip", "")
            mac = device.get("mac", "")
            mac_result = mac_oui_results.get(mac)
            ttl_result = ttl_results.get(ip)
            port_result = port_scan_results.get(ip)
            results[ip or mac] = self.detect(device, mac_result, ttl_result, port_result)
        return results

