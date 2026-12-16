"""告警通知：设备离线 / SNMP 指标超阈值 / SNMP 无数据 的可配置多渠道告警。"""
from django.db import models


class AlertConfig(models.Model):
    """全局告警配置（单行，pk=1，首次读取自动建行）。"""

    offline_enabled = models.BooleanField(default=True, verbose_name="设备离线告警")
    threshold_enabled = models.BooleanField(default=True, verbose_name="指标与SNMP告警",
                                            help_text="指标超阈值 / SNMP不可达 / SNMP无数据")
    cooldown_minutes = models.IntegerField(default=30, verbose_name="重复告警冷却(分钟)",
                                           help_text="同一设备同一类型告警的重复发送间隔")
    verify_before_send = models.BooleanField(default=True, verbose_name="告警前复检",
                                             help_text="离线告警推送前再探测两轮，确认仍不可达才发送")
    watch_interval_minutes = models.IntegerField(default=2, verbose_name="告警后跟踪间隔(分钟)",
                                                 help_text="离线告警发出后按此间隔持续探测，恢复立即通知")
    # 采集不到数据但资产仍在、或已知无需告警的设备：支持按 IP / 网段 / 名称关键字忽略
    ignore_rules = models.TextField(blank=True, null=True, verbose_name="告警忽略规则",
                                    help_text="每行一条：完整IP、网段前缀（192.0.2.*）或设备名关键字")
    homepage_enabled = models.BooleanField(default=True, verbose_name="首页横幅告警")
    feishu_enabled = models.BooleanField(default=False, verbose_name="飞书机器人")
    feishu_webhook = models.CharField(max_length=512, blank=True, null=True,
                                      verbose_name="飞书 Webhook 地址")
    email_enabled = models.BooleanField(default=False, verbose_name="邮件告警")
    email_host = models.CharField(max_length=128, blank=True, null=True, verbose_name="SMTP服务器")
    email_port = models.IntegerField(default=465, verbose_name="SMTP端口")
    email_user = models.CharField(max_length=128, blank=True, null=True, verbose_name="发件账号")
    email_password = models.CharField(max_length=128, blank=True, null=True,
                                      verbose_name="发件密码/授权码")
    email_use_ssl = models.BooleanField(default=True, verbose_name="使用SSL(465端口)",
                                        help_text="关闭则使用 STARTTLS(587端口)")
    email_recipients = models.CharField(max_length=512, blank=True, null=True,
                                        verbose_name="收件人(逗号分隔)")

    class Meta:
        db_table = "net_alert_config"
        verbose_name = "告警配置"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class AlertRecord(models.Model):
    """告警流水：每次实际发出的告警留一条，恢复后自动闭环。"""

    time = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="告警时间")
    kind = models.CharField(max_length=32, verbose_name="类型")  # offline / threshold / snmp
    kind_display = models.CharField(max_length=32, blank=True, null=True, verbose_name="类型显示")
    level = models.CharField(max_length=16, verbose_name="级别")  # 严重 / 告警
    source_ip = models.CharField(max_length=64, blank=True, null=True, db_index=True,
                                 verbose_name="设备IP")
    asset_name = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备名称")
    title = models.CharField(max_length=200, blank=True, null=True, verbose_name="告警内容")
    channels = models.CharField(max_length=200, blank=True, null=True, verbose_name="已通知渠道")
    resolved = models.BooleanField(default=False, db_index=True, verbose_name="已恢复")
    resolved_at = models.DateTimeField(blank=True, null=True, verbose_name="恢复时间")

    class Meta:
        db_table = "net_alert_record"
        verbose_name = "告警记录"
        ordering = ("-time",)
