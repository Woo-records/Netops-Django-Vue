# -*- coding: utf-8 -*-
"""
无线设备非法接入检测系统 - 主程序
==================================
完整流程：
1. 从MySQL读取无线设备数据
2. 从飞书多维表格读取授权白名单
3. 对每个设备做多维度OS识别（MAC OUI + TTL + 端口扫描 + DB类型）
4. 比对得出非授权设备
5. 排除Linux/Android/iOS/网络设备
6. 生成HTML+CSV报告
7. （可选）发送邮件

用法：
    python main.py                 # 正式运行
    python main.py --test          # 用模拟数据测试（不连数据库/飞书）
    python main.py --skip-scan     # 跳过TTL和端口扫描（快速比对）
    python main.py --no-mail       # 不发邮件
    python main.py --verbose       # 详细日志

⚠️ 上线前必过项：`--test` 走的是 mock 数据，与真实链路差异较大，
mock 通过 ≠ 真实可用。任何改动上线前，务必用「真实数据 + 不发邮件」跑一遍：
    python main.py --no-mail       # 连真实 MySQL/飞书，只不发邮件
确认日志无报错、报告生成正常后，再恢复 cron 正式运行。
"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime

# 确保能导入同目录模块
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

import config
from modules.db_reader import MySQLReader
from modules.feishu_reader import FeishuReader
from modules.mac_oui_lookup import MACOUILookup
from modules.ttl_detector import TTLDetector
from modules.port_scanner import PortScanner
from modules.os_detector import OSDetector
from modules.comparator import Comparator
from modules.reporter import Reporter, TERMINAL_LABELS
from modules.mailer import Mailer

logger = logging.getLogger("main")


class PDFRequiredError(RuntimeError):
    pass


def setup_logging(verbose: bool = False):
    """配置日志"""
    level = logging.DEBUG if verbose else getattr(logging, config.LOG_CONFIG["level"])
    fmt = config.LOG_CONFIG["format"]

    # 控制台
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(fmt))
    console.setLevel(level)

    # 文件
    os.makedirs(config.LOG_DIR, exist_ok=True)
    log_file = os.path.join(config.LOG_DIR, f"run_{datetime.now().strftime('%Y%m%d')}.log")
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(fmt))
    file_handler.setLevel(level)

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    root.addHandler(console)
    root.addHandler(file_handler)


def load_mock_data():
    """加载模拟数据（测试模式），含mock的扫描结果"""
    from test.mock_data import generate_mock_db_devices, generate_mock_authorized, generate_mock_scan_results
    logger.info("===== 测试模式：使用模拟数据（含mock扫描结果）=====")
    db_devices = generate_mock_db_devices()
    authorized = generate_mock_authorized(db_devices)  # 复用db_devices保证MAC一致
    ttl_results, port_scan_results = generate_mock_scan_results(db_devices)
    logger.info(f"模拟数据: DB设备 {len(db_devices)} 台, 授权设备 {len(authorized)} 台, mock扫描结果已就绪")
    return db_devices, authorized, ttl_results, port_scan_results


def main():
    parser = argparse.ArgumentParser(description="无线设备非法接入检测")
    parser.add_argument("--test", action="store_true", help="使用模拟数据测试")
    parser.add_argument("--skip-scan", action="store_true", help="跳过TTL和端口扫描")
    parser.add_argument("--no-mail", action="store_true", help="不发送邮件")
    parser.add_argument("--verbose", action="store_true", help="详细日志")
    parser.add_argument("--only-db", action="store_true", help="只读取DB，不读取飞书（调试用）")
    args = parser.parse_args()

    setup_logging(args.verbose)
    logger.info("=" * 60)
    logger.info("无线设备非法接入检测系统启动")
    logger.info("=" * 60)

    start_time = time.time()

    try:
        # ========== Step 1: 读取数据源 ==========
        scan_metadata = {
            "scan_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "mysql_source": "",
            "feishu_source": "",
        }
        mock_ttl_results = {}
        mock_port_scan_results = {}

        if args.test:
            db_devices, authorized_devices, mock_ttl_results, mock_port_scan_results = load_mock_data()
            scan_metadata["mysql_source"] = "mock_data"
            scan_metadata["feishu_source"] = "mock_data"
        else:
            # 读MySQL
            logger.info("Step 1.1: 读取MySQL无线设备数据...")
            db_reader = MySQLReader(config.DB_CONFIG)
            db_devices = db_reader.fetch_devices()
            scan_metadata.update(db_reader.last_snapshot.public)
            scan_metadata["mysql_source"] = (
                f"aruba://{config.SOURCE_CONFIG['source_host']}/global-users"
                if config.SOURCE_CONFIG.get('mode') == 'controller_readonly' else
                f"mysql://{config.DB_CONFIG['host']}:{config.DB_CONFIG['port']}/{config.DB_CONFIG['database']}/{config.DB_CONFIG['table']}"
            )

            if args.only_db:
                authorized_devices = []
                scan_metadata["feishu_source"] = "skipped"
            else:
                # 读飞书
                logger.info("Step 1.2: 读取飞书多维表格授权白名单...")
                feishu_reader = FeishuReader(config.FEISHU_CONFIG)
                authorized_devices = feishu_reader.fetch_authorized_macs()
                scan_metadata["feishu_source"] = f"feishu({config.FEISHU_CONFIG['mode']})"

        logger.info(f"数据源就绪: DB={len(db_devices)}台, 授权={len(authorized_devices)}台")

        # ========== Step 2: MAC OUI 厂商识别（所有设备）==========
        logger.info("Step 2: MAC OUI 厂商识别...")
        mac_lookup = MACOUILookup(config.OS_DETECTION_WEIGHTS["oui_vendor_rules"])
        mac_oui_results = {}
        for device in db_devices:
            mac = device.get("mac", "")
            if mac:
                mac_oui_results[mac] = mac_lookup.lookup(mac)
        logger.info(f"MAC OUI识别完成: {len(mac_oui_results)} 台")

        # ========== Step 3: TTL 探测 ==========
        ttl_results = {}
        if args.test:
            ttl_results = mock_ttl_results
            reachable = sum(1 for r in ttl_results.values() if r.get("reachable"))
            logger.info(f"Step 3: TTL探测（mock模式，{reachable}/{len(ttl_results)} 可达）")
        elif config.RUN_MODE["enable_ttl_detect"] and not args.skip_scan:
            logger.info("Step 3: TTL 探测...")
            ttl_detector = TTLDetector(config.TTL_CONFIG)
            ttl_max_workers = config.TTL_CONFIG.get("max_workers", 100)

            # === 优化：先做快速OS预识别，排除明确手机，只对剩余设备做TTL ===
            # 用 DB device_type + hostname + MAC OUI 快速判定，明确手机直接跳过TTL
            os_detector_pre = OSDetector(config.OS_DETECTION_WEIGHTS, config.TERMINAL_TYPE_MAP)
            ttl_skip_devices = []
            ttl_need_devices = []
            for d in db_devices:
                ip = d.get("ip", "")
                mac = d.get("mac", "")
                mac_r = mac_oui_results.get(mac)
                # 快速OS识别（不含TTL和端口，只用DB+hostname+MAC）
                quick_os = os_detector_pre.detect(d, mac_r, None, None)
                terminal = quick_os.get("terminal_type", "unknown")
                if terminal == "phone":
                    ttl_skip_devices.append(d)  # 明确手机，跳过TTL
                else:
                    ttl_need_devices.append(d)  # 电脑/其他/未知，需要TTL辅助
            logger.info(f"TTL优化: 跳过{len(ttl_skip_devices)}台明确手机, 对{len(ttl_need_devices)}台设备做TTL探测")

            ips = [d.get("ip") for d in ttl_need_devices if d.get("ip")]
            if ips:
                from concurrent.futures import ThreadPoolExecutor, as_completed
                with ThreadPoolExecutor(max_workers=ttl_max_workers) as executor:
                    futures = {executor.submit(ttl_detector.detect, ip): ip for ip in ips}
                    for i, future in enumerate(as_completed(futures), 1):
                        ip = futures[future]
                        try:
                            ttl_results[ip] = future.result()
                        except Exception as e:
                            logger.debug(f"TTL探测 {ip} 失败: {e}")
                        if i % 50 == 0:
                            logger.info(f"TTL探测进度: {i}/{len(ips)}")
                reachable = sum(1 for r in ttl_results.values() if r.get("reachable"))
                logger.info(f"TTL探测完成: {reachable}/{len(ips)} 可达")
            else:
                logger.info("TTL探测完成: 无需探测设备（全部已识别为手机）")
        else:
            logger.info("Step 3: 跳过TTL探测（配置关闭或--skip-scan）")

        # ========== Step 4: 端口扫描（仅对非授权设备，减少扫描量）==========
        # 先做初步比对找出非授权设备
        logger.info("Step 4a: 初步比对找出非授权设备...")
        comparator = Comparator(
            config.EXCLUDE_TERMINAL, config.TARGET_TERMINAL, config.INCLUDE_UNKNOWN,
            config.REPORT_CONFIG["risk_levels"]
        )
        # 临时OS识别（不含端口扫描结果，先做初步过滤）
        os_detector_pre = OSDetector(config.OS_DETECTION_WEIGHTS, config.TERMINAL_TYPE_MAP)
        os_results_pre = {}
        for device in db_devices:
            ip = device.get("ip", "")
            mac = device.get("mac", "")
            mac_r = mac_oui_results.get(mac)
            ttl_r = ttl_results.get(ip)
            os_results_pre[ip or mac] = os_detector_pre.detect(device, mac_r, ttl_r, None)

        # 初步比对，找出非授权设备
        preliminary = comparator.compare(db_devices, authorized_devices, os_results_pre)
        unauthorized_devices = [item["device"] for item in preliminary["unauthorized"]]
        logger.info(f"初步比对: 非授权设备 {len(unauthorized_devices)} 台，将进行端口扫描")

        # 端口扫描
        port_scan_results = {}
        if args.test:
            ips_to_scan = [d.get("ip") for d in unauthorized_devices if d.get("ip")]
            port_scan_results = {ip: mock_port_scan_results.get(ip, {"ip": ip, "ports": {}, "open_ports": [], "os_hints": []}) for ip in ips_to_scan}
            logger.info(f"Step 4b: 端口扫描（mock模式，{len(port_scan_results)} 台）")
        elif config.RUN_MODE["enable_port_scan"] and not args.skip_scan and unauthorized_devices:
            logger.info("Step 4b: 端口扫描（仅非授权设备）...")
            port_scanner = PortScanner(config.PORT_SCAN_CONFIG)
            ips_to_scan = [d.get("ip") for d in unauthorized_devices if d.get("ip")]
            port_scan_results = port_scanner.scan_batch(ips_to_scan)
        else:
            logger.info("Step 4b: 跳过端口扫描")

        # ========== Step 5: 最终OS识别（含端口扫描结果）==========
        logger.info("Step 5: 最终OS识别（含端口扫描结果）...")
        os_detector = OSDetector(config.OS_DETECTION_WEIGHTS, config.TERMINAL_TYPE_MAP)
        os_results_final = {}
        for device in db_devices:
            ip = device.get("ip", "")
            mac = device.get("mac", "")
            mac_r = mac_oui_results.get(mac)
            ttl_r = ttl_results.get(ip)
            port_r = port_scan_results.get(ip)
            os_results_final[ip or mac] = os_detector.detect(device, mac_r, ttl_r, port_r)

        # ========== Step 6: 最终比对 ==========
        logger.info("Step 6: 最终比对与风险分级...")
        final_result = comparator.compare(db_devices, authorized_devices, os_results_final)

        # ========== Step 7: 生成报告 ==========
        duration = round(time.time() - start_time, 2)
        scan_metadata["duration_sec"] = duration
        logger.info(f"Step 7: 生成报告（耗时 {duration}s）...")
        reporter = Reporter(config.REPORT_CONFIG, config.REPORT_DIR)
        report_paths = reporter.generate(final_result, scan_metadata)

        # PDF报告（HTML打印版经WeasyPrint转换，邮件附件用）
        pdf_path = None
        if config.REPORT_CONFIG.get("pdf", True):
            try:
                from modules.pdf_report import PDFReporter
                pdf_reporter = PDFReporter(config.REPORT_CONFIG, config.REPORT_DIR)
                pdf_path = pdf_reporter.generate(final_result, reporter, scan_metadata)
                report_paths["pdf_path"] = pdf_path
            except Exception:
                raise PDFRequiredError("必需PDF生成失败，未宣告本轮成功") from None

        # ========== Step 8: 发送邮件（可选）==========
        if not args.no_mail and config.SMTP_CONFIG.get("enabled"):
            logger.info("Step 8: 发送邮件...")
            mailer = Mailer(config.SMTP_CONFIG)
            subject = f"无线设备审计报告 {datetime.now().strftime('%Y-%m-%d')}"
            summary = final_result["summary"]

            # 中高危设备明细（critical=高危 / high=中高 / medium=中），直接在邮件正文中展示
            alert_levels = ("critical", "high", "medium")
            alert_items = [it for it in final_result["unauthorized"] if it["risk_level"] in alert_levels]
            by_risk = summary.get('by_risk', {})

            def _kv(label, value, bold=False, color=""):
                vc = f"color:{color};" if color else ""
                vb = "font-weight:bold;" if bold else ""
                return (f'<tr><td style="padding:6px 14px;border:1px solid #e3e6ec;background:#f5f6fa;font-size:13px;width:200px;">{label}</td>'
                        f'<td style="padding:6px 14px;border:1px solid #e3e6ec;font-size:13px;{vc}{vb}">{value}</td></tr>')

            if alert_items:
                alert_rows = ""
                for i, it in enumerate(alert_items):
                    d = it["device"]
                    os_r = it["os_result"]
                    risk_info = it["risk_info"]
                    t_type = os_r.get("terminal_type", "unknown")
                    t_label = TERMINAL_LABELS.get(t_type, t_type)
                    device_type = f"{t_label} / {os_r.get('final_os', 'N/A')}"
                    chain = os_r.get("judgment_chain", [])
                    chain_text = "<br/>".join(chain) if chain else "无（基于DB类型保留）"
                    bg = "#f7f9fc" if i % 2 else "#ffffff"
                    base = f"padding:8px 10px;border:1px solid #e3e6ec;vertical-align:top;background:{bg};"
                    badge = ("display:inline-block;min-width:48px;text-align:center;padding:4px 0;"
                             "border-radius:4px;color:#fff;font-size:12px;font-weight:bold;"
                             f"background:{risk_info.get('color', '')};")
                    mono = "font-family:Consolas,'Courier New',monospace;font-size:12px;"
                    alert_rows += (
                        "<tr>"
                        f'<td style="{base}text-align:center;"><span style="{badge}">{risk_info.get("label", "")}</span></td>'
                        f'<td style="{base}{mono}">{d.get("ip", "")}</td>'
                        f'<td style="{base}font-size:13px;">{d.get("name", "") or "-"}</td>'
                        f'<td style="{base}{mono}">{d.get("mac", "")}</td>'
                        f'<td style="{base}font-size:13px;">{device_type}</td>'
                        f'<td style="{base}font-size:12px;color:#555;line-height:1.6;">{chain_text}</td>'
                        "</tr>"
                    )
                th = 'style="padding:9px 10px;border:1px solid #2c3e50;background:#2c3e50;color:#fff;font-size:12px;text-align:left;"'
                headers = "".join(f'<th {th}>{h}</th>' for h in ["风险", "IP", "用户名", "MAC", "设备类型", "判断条件"])
                alert_html = f"""
                <h3 style="color:#dc3545;margin:18px 0 8px;font-size:15px;">需关注设备（{len(alert_items)} 台）</h3>
                <table style="width:100%;border-collapse:collapse;table-layout:fixed;">
                    <colgroup>
                        <col style="width:64px"><col style="width:118px"><col style="width:150px">
                        <col style="width:152px"><col style="width:140px">
                    </colgroup>
                    <tr>{headers}</tr>
                    {alert_rows}
                </table>"""
            else:
                alert_html = ('<p style="color:#28a745;margin-top:14px;"><strong>本次未发现高危/中危设备，'
                              '扫描结果正常。</strong></p>')

            html_body = f"""
            <div style="font-family:'Microsoft YaHei','Segoe UI',sans-serif;max-width:1050px;color:#2c3e50;">
            <h2 style="margin:0 0 4px;font-size:18px;">无线设备非法接入审计报告</h2>
            <p style="color:#777;font-size:13px;margin:0 0 14px;">扫描时间: {scan_metadata['scan_time']} | 耗时: {duration}s</p>
            <h3 style="margin:0 0 8px;font-size:15px;">概览</h3>
            <table style="border-collapse:collapse;min-width:480px;">
                {_kv("DB无线设备总数", summary['total_db'])}
                {_kv("已授权(合法)", summary['authorized_in_db_count'])}
                {_kv("非授权设备", summary['unauthorized_count'], True, "#dc3545")}
                {_kv("已排除(手机/网络设备)", summary['excluded_count'])}
                {_kv("高危(critical)", by_risk.get('critical', 0), True, "#dc3545")}
                {_kv("中高(high)", by_risk.get('high', 0), True, "#fd7e14")}
                {_kv("中(medium)", by_risk.get('medium', 0), True, "#e0a800")}
            </table>
            {alert_html}
            <p style="color:#777;font-size:12px;margin-top:14px;">完整报告见PDF附件（含全部非授权设备明细与判定证据链）。</p>
            </div>
            """

            # 附件：优先PDF，未安装reportlab时降级为HTML+CSV
            if pdf_path:
                attachments = [pdf_path]
            else:
                attachments = list(report_paths.values())
            # 03-P1-3 修复：SMTP 发送失败只记日志，不再让整轮 raise。
            # 报告此时已生成完毕，邮件只是通知通道之一；发不出去不应被误判为「审计失败」。
            try:
                mailer.send_report(config.SMTP_CONFIG["to_addrs"], subject, html_body, attachments)
                logger.info("邮件发送成功")
            except Exception as e:
                logger.error(f"邮件发送失败（报告已生成，仅通知未送达）: {e}")
        else:
            logger.info("Step 8: 跳过邮件发送")

        # ========== 输出汇总 ==========
        logger.info("=" * 60)
        logger.info("审计完成汇总:")
        logger.info(f"  DB设备总数:    {final_result['summary']['total_db']}")
        logger.info(f"  已授权(合法):  {final_result['summary']['authorized_in_db_count']}")
        logger.info(f"  非授权设备:    {final_result['summary']['unauthorized_count']}")
        logger.info(f"  已排除:        {final_result['summary']['excluded_count']}")
        logger.info(f"  风险分布:      {final_result['summary']['by_risk']}")
        logger.info(f"  报告路径:      {report_paths}")
        logger.info(f"  总耗时:        {duration}s")
        logger.info("=" * 60)

        return final_result, report_paths

    except Exception as e:
        logger.error("运行失败，异常类型=%s", type(e).__name__)
        raise


if __name__ == "__main__":
    # A direct timer invocation must not bypass the service's shared lock/deadline.
    from cycle_cli import main as supervised_main
    raise SystemExit(supervised_main())

