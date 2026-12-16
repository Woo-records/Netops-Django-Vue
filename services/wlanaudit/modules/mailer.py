# -*- coding: utf-8 -*-
"""
邮件发送模块（可选）
==================
当 SMTP_CONFIG.enabled = True 时启用。
支持SSL(465)和STARTTLS(587)。
"""

import logging
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from typing import List

logger = logging.getLogger(__name__)


class Mailer:
    """邮件发送器"""

    def __init__(self, smtp_config: dict):
        self.config = smtp_config
        self.enabled = smtp_config.get("enabled", False)

    def send_report(self, to_addrs: List[str], subject: str,
                    html_body: str, attachments: List[str] = None):
        """
        发送报告邮件
        :param to_addrs: 收件人列表
        :param subject: 主题
        :param html_body: HTML正文
        :param attachments: 附件路径列表
        """
        if not self.enabled:
            logger.info("邮件发送未启用，跳过")
            return False

        if not to_addrs:
            logger.warning("无收件人，跳过邮件发送")
            return False

        msg = MIMEMultipart()
        msg["From"] = self.config["from_addr"]
        msg["To"] = ", ".join(to_addrs)
        msg["Subject"] = f"{self.config.get('subject_prefix','')} {subject}"

        msg.attach(MIMEText(html_body, "html", "utf-8"))

        # 添加附件
        for path in (attachments or []):
            if path and os.path.exists(path):
                with open(path, "rb") as f:
                    part = MIMEApplication(f.read(), Name=os.path.basename(path))
                part["Content-Disposition"] = f'attachment; filename="{os.path.basename(path)}"'
                msg.attach(part)

        try:
            host = self.config["host"]
            port = self.config["port"]
            use_ssl = self.config.get("use_ssl", True)

            if use_ssl:
                server = smtplib.SMTP_SSL(host, port, timeout=30)
            else:
                server = smtplib.SMTP(host, port, timeout=30)
                server.starttls()

            server.login(self.config["username"], self.config["password"])
            server.sendmail(self.config["from_addr"], to_addrs, msg.as_string())
            server.quit()
            logger.info(f"邮件已发送至 {to_addrs}")
            return True
        except Exception as e:
            logger.error(f"邮件发送失败: {e}", exc_info=True)
            return False
