# -*- coding: utf-8 -*-
"""
PDF报告生成模块（HTML → PDF）
==============================
复用Reporter的HTML渲染（打印优化样式PRINT_CSS），通过WeasyPrint转换为PDF，
视觉效果与HTML报告基本一致（同样的banner、统计卡片、风险配色、表格）。

服务器依赖安装：
    pip3 install weasyprint
    # Debian/Ubuntu 还需要pango系统库与中文字体：
    apt-get install -y libpango-1.0-0 libpangocairo-1.0-0 fonts-wqy-microhei

未安装依赖时由 main.py 捕获ImportError自动降级为HTML附件，不影响主流程。
"""

import logging
import os
from datetime import datetime

logger = logging.getLogger(__name__)


class PDFReporter:
    """HTML→PDF 报告转换器（WeasyPrint）"""

    def __init__(self, report_config: dict, report_dir: str):
        self.config = report_config
        self.report_dir = report_dir
        os.makedirs(report_dir, exist_ok=True)

    def generate(self, compare_result: dict, reporter, scan_metadata: dict = None) -> str:
        """
        :param compare_result: 比对结果
        :param reporter: Reporter实例（复用其build_metadata与render_pdf_html）
        :param scan_metadata: 扫描元数据
        :return: PDF文件路径
        """
        try:
            from weasyprint import HTML
        except ImportError:
            raise ImportError(
                "weasyprint未安装，无法生成PDF。"
                "安装: pip3 install weasyprint && "
                "apt-get install -y libpango-1.0-0 libpangocairo-1.0-0 fonts-wqy-microhei")

        meta = reporter.build_metadata(scan_metadata)
        html_str = reporter.render_pdf_html(compare_result, meta)

        ts_str = datetime.strptime(meta["scan_time"], "%Y-%m-%d %H:%M:%S").strftime("%Y%m%d_%H%M%S")
        pdf_path = os.path.join(self.report_dir, f"report_{ts_str}.pdf")

        try:
            # Audit data must not make the PDF renderer fetch a URL or read local files.
            def refuse_external_resource(url, *args, **kwargs):
                raise ValueError("External PDF resources are disabled")
            HTML(string=html_str, url_fetcher=refuse_external_resource).write_pdf(pdf_path)
        except Exception as e:
            # 常见失败：缺少pango系统库或中文字体
            raise RuntimeError(
                f"PDF转换失败: {e}。请检查: "
                "apt-get install -y libpango-1.0-0 libpangocairo-1.0-0 fonts-wqy-microhei") from e

        logger.info(f"PDF报告已生成: {pdf_path}")
        return pdf_path

