# -*- coding: utf-8 -*-
"""
报告生成模块 v3
================
生成三种报告：
1. HTML日报：顶部显眼时间标注 + 终端类型/MAC类型/矛盾处理列
2. CSV明细：便于二次处理
3. PDF：复用HTML渲染 + 打印优化样式（供 pdf_report.py 转换，视觉与HTML一致）
"""

import csv
import logging
import os
from datetime import datetime
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

# 终端类型中文标签
TERMINAL_LABELS = {
    "phone": "手机", "computer": "电脑", "other": "其他", "unknown": "待复核",
}
TERMINAL_COLORS = {
    "phone": "#6c757d", "computer": "#dc3545", "other": "#adb5bd", "unknown": "#ffc107",
}

# 屏幕版CSS（HTML报告用）
SCREEN_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; background: #f5f7fa; color: #2c3e50; line-height: 1.6; }
.container { max-width: 1500px; margin: 0 auto; padding: 20px; }
.time-banner { background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%); color: #fff; padding: 28px 32px; border-radius: 10px; margin-bottom: 24px; box-shadow: 0 4px 15px rgba(0,0,0,0.15); }
.time-banner .scan-time { font-size: 32px; font-weight: bold; letter-spacing: 1px; }
.time-banner .scan-meta { font-size: 14px; opacity: 0.85; margin-top: 8px; }
.time-banner .scan-meta span { margin-right: 24px; }
.time-banner .gen-badge { float: right; background: rgba(255,255,255,0.15); padding: 6px 16px; border-radius: 20px; font-size: 12px; }
.section { background: #fff; border-radius: 8px; padding: 20px; margin-bottom: 20px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
.section h2 { color: #1a1a2e; font-size: 18px; margin-bottom: 16px; padding-left: 10px; border-left: 4px solid #4a6cf7; }
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px; margin-bottom: 20px; }
.stat-card { background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: #fff; padding: 20px; border-radius: 8px; }
.stat-card.green { background: linear-gradient(135deg, #11998e 0%, #38ef7d 100%); }
.stat-card.red { background: linear-gradient(135deg, #eb3349 0%, #f45c43 100%); }
.stat-card.gray { background: linear-gradient(135deg, #485563 0%, #29323c 100%); }
.stat-card .num { font-size: 32px; font-weight: bold; }
.stat-card .label { font-size: 13px; opacity: 0.9; }
.risk-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
.risk-card { background: #fff; padding: 16px; border-radius: 6px; border: 1px solid #e9ecef; }
.risk-label { font-size: 16px; font-weight: bold; }
.risk-count { font-size: 28px; font-weight: bold; margin: 4px 0; color: #2c3e50; }
.risk-desc { font-size: 12px; color: #6c757d; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { background: #f8f9fc; color: #495057; padding: 10px 8px; text-align: left; border-bottom: 2px solid #dee2e6; font-weight: 600; position: sticky; top: 0; }
td { padding: 8px; border-bottom: 1px solid #e9ecef; vertical-align: top; }
tr:hover { background: #f8f9fc; }
.mono { font-family: "Consolas", "Monaco", monospace; font-size: 12px; }
.small { font-size: 11px; color: #6c757d; }
.muted { color: #adb5bd; font-style: italic; }
.badge { display: inline-block; padding: 3px 10px; border-radius: 12px; color: #fff; font-size: 11px; font-weight: bold; }
.risk-critical { background: #fff5f5; } .risk-high { background: #fff8f0; }
.risk-medium { background: #fffdf0; } .risk-low { background: #f0fff4; }
.alert { background: #fff5f5; border-left: 4px solid #dc3545; padding: 12px 16px; border-radius: 4px; margin-bottom: 16px; }
.alert.ok { background: #f0fff4; border-left-color: #28a745; }
.alert.ok strong { color: #28a745; }
.alert strong { color: #dc3545; }
.conflict-badge { background: #fff3cd; color: #856404; padding: 2px 8px; border-radius: 10px; font-size: 11px; }
.footer { text-align: center; color: #adb5bd; font-size: 12px; margin-top: 30px; padding-top: 20px; border-top: 1px solid #e9ecef; }
"""

# 打印版CSS（PDF用）：A4横版、grid改inline-block、去sticky、加分页控制、加表格边框
PRINT_CSS = """
@page { size: A4 landscape; margin: 11mm 10mm; }
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: "Microsoft YaHei", "WenQuanYi Micro Hei", "Noto Sans CJK SC", sans-serif; background: #fff; color: #2c3e50; line-height: 1.5; font-size: 12px; }
.container { padding: 0; }
.time-banner { background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%); color: #fff; padding: 16px 24px; border-radius: 8px; margin-bottom: 14px; }
.time-banner .scan-time { font-size: 22px; font-weight: bold; letter-spacing: 1px; }
.time-banner .scan-meta { font-size: 10px; opacity: 0.85; margin-top: 6px; }
.time-banner .scan-meta span { margin-right: 18px; }
.time-banner .gen-badge { float: right; background: rgba(255,255,255,0.15); padding: 4px 12px; border-radius: 14px; font-size: 10px; }
.section { margin-bottom: 14px; }
.section h2 { color: #1a1a2e; font-size: 14px; margin-bottom: 10px; padding-left: 8px; border-left: 4px solid #4a6cf7; page-break-after: avoid; }
.stats-grid { margin-bottom: 10px; }
.stats-grid::after { content: ""; display: block; clear: both; }
.stat-card { float: left; width: 24.25%; height: 66px; color: #fff; padding: 10px 14px; border-radius: 8px; margin-right: 1%; overflow: hidden; }
.stat-card:last-child { margin-right: 0; }
.stat-card { background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); }
.stat-card.green { background: linear-gradient(135deg, #11998e 0%, #38ef7d 100%); }
.stat-card.red { background: linear-gradient(135deg, #eb3349 0%, #f45c43 100%); }
.stat-card.gray { background: linear-gradient(135deg, #485563 0%, #29323c 100%); }
.stat-card .num { font-size: 22px; font-weight: bold; line-height: 28px; }
.stat-card .label { font-size: 10px; opacity: 0.92; line-height: 16px; }
.risk-grid { margin-bottom: 8px; }
.risk-grid::after { content: ""; display: block; clear: both; }
.risk-card { float: left; width: 24.25%; height: 80px; padding: 8px 12px; border-radius: 6px; border: 1px solid #e9ecef; margin-right: 1%; background: #fff; overflow: hidden; }
.risk-card:last-child { margin-right: 0; }
.risk-label { font-size: 11px; font-weight: bold; line-height: 14px; }
.risk-count { font-size: 18px; font-weight: bold; margin: 1px 0; color: #2c3e50; line-height: 22px; }
.risk-desc { font-size: 8px; color: #6c757d; line-height: 11px; }
table { width: 100%; border-collapse: collapse; font-size: 10px; }
th { background: #eef1f7; color: #343a40; padding: 6px 5px; text-align: left; border: 1px solid #d5d9e2; font-weight: 600; }
td { padding: 5px; border: 1px solid #e0e3ea; vertical-align: top; }
.mono { font-family: "Consolas", "Monaco", monospace; font-size: 9px; }
.small { font-size: 8.5px; color: #6c757d; }
.muted { color: #adb5bd; font-style: italic; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 10px; color: #fff; font-size: 9px; font-weight: bold; }
.risk-critical { background: #fff5f5; } .risk-high { background: #fff8f0; }
.risk-medium { background: #fffdf0; } .risk-low { background: #f0fff4; }
.alert { background: #fff5f5; border-left: 4px solid #dc3545; padding: 8px 12px; border-radius: 4px; margin-bottom: 10px; }
.alert.ok { background: #f0fff4; border-left-color: #28a745; }
.alert.ok strong { color: #28a745; }
.alert strong { color: #dc3545; }
.conflict-badge { background: #fff3cd; color: #856404; padding: 2px 8px; border-radius: 10px; font-size: 9px; }
.footer { text-align: center; color: #adb5bd; font-size: 9px; margin-top: 16px; padding-top: 10px; border-top: 1px solid #e9ecef; }
tr { page-break-inside: avoid; }
"""


class Reporter:
    """报告生成器 v3"""

    def __init__(self, report_config: dict, report_dir: str):
        self.config = report_config
        self.report_dir = report_dir
        os.makedirs(report_dir, exist_ok=True)

    def build_metadata(self, scan_metadata: Dict[str, Any] = None) -> Dict[str, str]:
        """构建报告元信息（HTML与PDF共用）"""
        timestamp = datetime.strptime(scan_metadata["scan_time"], "%Y-%m-%d %H:%M:%S") if scan_metadata and scan_metadata.get("scan_time") else datetime.now()
        return {
            "scan_time": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            "scan_date": timestamp.strftime("%Y年%m月%d日"),
            "scan_weekday": ["周一","周二","周三","周四","周五","周六","周日"][timestamp.weekday()],
            "scan_duration_sec": (scan_metadata or {}).get("duration_sec", "-"),
            "mysql_source": (scan_metadata or {}).get("mysql_source", ""),
            "feishu_source": (scan_metadata or {}).get("feishu_source", ""),
        }

    def generate(self, compare_result: Dict[str, Any],
                 scan_metadata: Dict[str, Any] = None) -> Dict[str, str]:
        """生成HTML+CSV报告"""
        meta = self.build_metadata(scan_metadata)
        ts_str = datetime.strptime(meta["scan_time"], "%Y-%m-%d %H:%M:%S").strftime("%Y%m%d_%H%M%S")

        paths = {}
        if self.config.get("html", True):
            html_path = os.path.join(self.report_dir, f"report_{ts_str}.html")
            html = self._render_html(compare_result, meta, css=SCREEN_CSS)
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(html)
            paths["html_path"] = html_path
            logger.info(f"HTML报告已生成: {html_path}")

        if self.config.get("csv", True):
            csv_path = os.path.join(self.report_dir, f"report_{ts_str}.csv")
            self._render_csv(compare_result, csv_path, meta)
            paths["csv_path"] = csv_path
            logger.info(f"CSV报告已生成: {csv_path}")
        return paths

    def render_pdf_html(self, compare_result: Dict[str, Any],
                        meta: Dict[str, str]) -> str:
        """生成打印优化版HTML（供PDF转换），视觉风格与HTML报告一致"""
        return self._render_html(compare_result, meta, css=PRINT_CSS)

    def _render_html(self, result: Dict[str, Any], meta: Dict[str, str],
                     css: str = None) -> str:
        summary = result["summary"]
        unauthorized = result["unauthorized"]
        excluded = result["excluded"]
        risk_levels = self.config["risk_levels"]
        css = css or SCREEN_CSS

        # 终端类型分布
        terminal_rows = ""
        for t_type, count in sorted(summary.get("by_terminal", {}).items(), key=lambda x: -x[1]):
            label = TERMINAL_LABELS.get(t_type, t_type)
            color = TERMINAL_COLORS.get(t_type, "#6c757d")
            terminal_rows += f'<tr><td><span style="color:{color};font-weight:bold">{label}</span></td><td>{count}</td></tr>'

        # OS分布
        os_rows = ""
        for os_name, count in sorted(summary.get("by_os", {}).items(), key=lambda x: -x[1]):
            os_rows += f"<tr><td>{os_name}</td><td>{count}</td></tr>"

        # ESSID分布
        essid_rows = ""
        for essid, count in sorted(summary.get("by_essid", {}).items(), key=lambda x: -x[1]):
            essid_rows += f"<tr><td>{essid}</td><td>{count}</td></tr>"

        # 风险卡片
        risk_cards = ""
        for level, info in risk_levels.items():
            count = summary.get("by_risk", {}).get(level, 0)
            risk_cards += f"""
            <div class="risk-card" style="border-left:4px solid {info['color']};">
                <div class="risk-label" style="color:{info['color']};">{info['label']}</div>
                <div class="risk-count">{count}</div>
                <div class="risk-desc">{info['desc']}</div>
            </div>"""

        # 非授权设备明细
        device_rows = ""
        for idx, item in enumerate(unauthorized, 1):
            d = item["device"]
            os_r = item["os_result"]
            risk_info = item["risk_info"]
            t_type = os_r.get("terminal_type", "unknown")
            t_label = TERMINAL_LABELS.get(t_type, t_type)
            t_color = TERMINAL_COLORS.get(t_type, "#6c757d")
            mac_type = os_r.get("mac_type", "UAA")
            conflict = "⚠ 是" if os_r.get("conflict_resolved") else ""
            chain_text = "<br>".join(os_r.get("judgment_chain", []))
            device_rows += f"""
            <tr class="risk-{item['risk_level']}">
                <td>{idx}</td>
                <td class="mono">{d.get('ip','')}</td>
                <td class="mono">{d.get('mac','')}<br><small class="muted">{mac_type}</small></td>
                <td>{d.get('name','') or '-'}</td>
                <td>{d.get('essid','') or '-'}</td>
                <td>{d.get('device_type','') or '-'}</td>
                <td><strong style="color:{t_color}">{t_label}</strong></td>
                <td>{os_r.get('final_os','')}<br><small>({os_r.get('final_confidence',0)*100:.0f}%)</small></td>
                <td><span class="badge" style="background:{risk_info.get('color','')}">{risk_info.get('label','')}</span></td>
                <td>{conflict}</td>
                <td class="small">{chain_text}</td>
            </tr>"""

        # 已排除设备
        excluded_rows = ""
        for item in excluded[:50]:
            d = item["device"]
            os_r = item["os_result"]
            t_type = os_r.get("terminal_type", "unknown")
            t_label = TERMINAL_LABELS.get(t_type, t_type)
            excluded_rows += f"""
            <tr>
                <td class="mono">{d.get('ip','')}</td>
                <td class="mono">{d.get('mac','')}</td>
                <td>{d.get('name','') or '-'}</td>
                <td>{t_label}</td>
                <td class="small">{item['exclude_reason']}</td>
            </tr>"""
        if len(excluded) > 50:
            excluded_rows += f'<tr><td colspan="5" class="muted">...还有 {len(excluded)-50} 条已省略</td></tr>'

        conflict_count = summary.get("conflict_resolved_count", 0)

        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>无线设备审计报告 - {meta['scan_time']}</title>
<style>{css}</style>
</head>
<body>
<div class="container">
    <!-- 显眼时间banner -->
    <div class="time-banner">
        <span class="gen-badge">自动生成</span>
        <div class="scan-time">{meta['scan_time']}</div>
        <div class="scan-meta">
            <span>{meta['scan_date']} {meta['scan_weekday']}</span>
            <span>耗时: {meta['scan_duration_sec']}s</span>
            <span>数据源: 近十分钟无线数据</span>
            <span>授权源: {meta['feishu_source']}</span>
        </div>
    </div>

    <div class="section">
        <h2>概览</h2>
        <div class="stats-grid">
            <div class="stat-card"><div class="num">{summary['total_db']}</div><div class="label">DB无线设备总数</div></div>
            <div class="stat-card green"><div class="num">{summary['authorized_in_db_count']}</div><div class="label">已授权(合法)</div></div>
            <div class="stat-card red"><div class="num">{summary['unauthorized_count']}</div><div class="label">非授权设备</div></div>
            <div class="stat-card gray"><div class="num">{summary['excluded_count']}</div><div class="label">已排除(手机/其他)</div></div>
        </div>
        <div class="risk-grid">{risk_cards}</div>
        {f'<div class="alert"><strong>⚠ 检测到 {conflict_count} 台设备存在hostname与DB类型矛盾，已自动处理（hostname优先，判定为AC误识别）</strong></div>' if conflict_count else ''}
    </div>

    <div class="section">
        <h2>非授权设备明细（按风险等级排序）</h2>
        {'<div class="alert ok"><strong>未发现非授权电脑设备</strong>，本次扫描结果正常。</div>' if not unauthorized else ''}
        <table>
            <thead><tr>
                <th>#</th><th>IP</th><th>MAC [类型]</th><th>设备名</th><th>SSID</th>
                <th>DB类型</th><th>终端类型</th><th>识别OS</th><th>风险</th><th>矛盾处理</th><th>判定证据链</th>
            </tr></thead>
            <tbody>{device_rows}</tbody>
        </table>
    </div>

    <div class="section">
        <h2>终端类型分布</h2>
        <table>
            <thead><tr><th>终端类型</th><th>数量</th></tr></thead>
            <tbody>{terminal_rows or '<tr><td colspan="2" class="muted">无数据</td></tr>'}</tbody>
        </table>
    </div>

    <div class="section">
        <h2>OS分布</h2>
        <table>
            <thead><tr><th>识别OS</th><th>数量</th></tr></thead>
            <tbody>{os_rows or '<tr><td colspan="2" class="muted">无数据</td></tr>'}</tbody>
        </table>
    </div>

    <div class="section">
        <h2>SSID分布（非授权设备）</h2>
        <table>
            <thead><tr><th>SSID</th><th>数量</th></tr></thead>
            <tbody>{essid_rows or '<tr><td colspan="2" class="muted">无数据</td></tr>'}</tbody>
        </table>
    </div>

    <div class="section">
        <h2>已排除设备（手机/其他）</h2>
        <table>
            <thead><tr><th>IP</th><th>MAC</th><th>设备名</th><th>终端类型</th><th>排除原因</th></tr></thead>
            <tbody>{excluded_rows or '<tr><td colspan="5" class="muted">无排除设备</td></tr>'}</tbody>
        </table>
    </div>

    <div class="footer">无线设备非法接入审计系统 v2 | 生成于 {meta['scan_time']}</div>
</div>
</body>
</html>"""

    def _render_csv(self, result: Dict[str, Any], csv_path: str, meta: Dict[str, str]):
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["# 无线设备非法接入审计报告"])
            w.writerow(["# 扫描时间", meta["scan_time"]])
            w.writerow(["# 日期", f"{meta.get('scan_date','')} {meta.get('scan_weekday','')}"])
            w.writerow(["# 耗时(秒)", meta["scan_duration_sec"]])
            w.writerow([])
            s = result["summary"]
            w.writerow(["## 概览"])
            w.writerow(["DB无线设备总数", s["total_db"]])
            w.writerow(["飞书授权设备数", s["total_authorized"]])
            w.writerow(["已授权(合法)", s["authorized_in_db_count"]])
            w.writerow(["非授权设备", s["unauthorized_count"]])
            w.writerow(["已排除", s["excluded_count"]])
            w.writerow(["矛盾数据处理次数", s.get("conflict_resolved_count", 0)])
            w.writerow([])
            w.writerow(["## 终端类型分布"])
            for t, c in sorted(s.get("by_terminal", {}).items(), key=lambda x: -x[1]):
                w.writerow([TERMINAL_LABELS.get(t, t), c])
            w.writerow([])

            w.writerow(["## 非授权设备明细"])
            w.writerow(["序号","IP","MAC","MAC类型","设备名","SSID","AP","DB类型",
                        "终端类型","识别OS","置信度","风险等级","风险标签","矛盾处理","判定证据链"])
            for idx, item in enumerate(result["unauthorized"], 1):
                d = item["device"]
                os_r = item["os_result"]
                chain = " | ".join(os_r.get("judgment_chain", []))
                w.writerow([
                    idx, d.get("ip",""), d.get("mac",""), os_r.get("mac_type","UAA"),
                    d.get("name",""), d.get("essid",""), d.get("ap_name",""), d.get("device_type",""),
                    TERMINAL_LABELS.get(os_r.get("terminal_type",""), os_r.get("terminal_type","")),
                    os_r.get("final_os",""), f"{os_r.get('final_confidence',0)*100:.0f}%",
                    item["risk_level"], item["risk_info"].get("label",""),
                    "是" if os_r.get("conflict_resolved") else "",
                    chain,
                ])
            w.writerow([])

            w.writerow(["## 已排除设备"])
            w.writerow(["IP","MAC","设备名","终端类型","排除原因"])
            for item in result["excluded"]:
                d = item["device"]
                os_r = item["os_result"]
                w.writerow([
                    d.get("ip",""), d.get("mac",""), d.get("name",""),
                    TERMINAL_LABELS.get(os_r.get("terminal_type",""), ""),
                    item["exclude_reason"],
                ])

