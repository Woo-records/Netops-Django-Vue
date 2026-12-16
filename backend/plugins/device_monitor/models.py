"""SNMP 指标配置。

历史上还有 DeviceMonitor（性能监控）/ DeviceMonitorLog（监控记录），
与设备巡检功能重复，已于 2026-11 合并进设备巡检（plugins/device_check），
表 net_device_monitor / net_device_monitor_log 由迁移删除。
"""
from django.db import models

from core.models import AuditModel

# 采集结果写入 DeviceCheck 的哪个字段
METRIC_KEY_CHOICES = (
    ("cpu", "CPU利用率"),
    ("memory", "内存利用率"),
    ("temp", "设备温度"),
    ("uptime", "运行时间"),
    ("disk", "磁盘"),
    ("power", "电源"),
    ("fan", "风扇"),
)

# SNMP 协议版本
SNMP_VERSION_CHOICES = (
    ("v1", "v1"),
    ("v2c", "v2c"),
    ("v3", "v3"),
)

# 指标模板适用的设备类型（=监控模板分组）；
# 采集任务按设备 asset_type 匹配：先取 device_type 为空的通用指标，再取对应类型的专用指标
SNMP_DEVICE_TYPE_CHOICES = (
    ("switch", "交换机"),
    ("firewall", "防火墙"),
    ("ac", "无线AC"),
    ("behavior", "行为管理"),
)


# 告警阈值支持的指标（只对"数值型百分比/温度"指标有意义）
THRESHOLD_KEY_CHOICES = (
    ("cpu", "CPU利用率"),
    ("memory", "内存利用率"),
    ("temp", "设备温度"),
)


class SnmpThreshold(AuditModel):
    """SNMP 告警阈值：采集值超过阈值时，巡检状态标为「告警」/「不正常」。

    - warning：告警阈值（黄色提醒）；critical：严重阈值（红色不正常）；
    - 每个指标一行，前端可在「SNMP告警阈值」页面直接调整。
    """
    key = models.CharField(max_length=32, choices=THRESHOLD_KEY_CHOICES, unique=True,
                           verbose_name="指标")
    warning = models.IntegerField(default=80, verbose_name="告警阈值",
                                  help_text="达到即标「告警」")
    critical = models.IntegerField(default=90, verbose_name="严重阈值",
                                   help_text="达到即标「不正常」")
    description = models.CharField(max_length=255, blank=True, null=True, verbose_name="备注")

    class Meta:
        db_table = "net_snmp_threshold"
        verbose_name = "SNMP告警阈值"
        ordering = ("id",)


class SnmpOid(AuditModel):
    """SNMP 指标配置：采集任务按这里配置的 OID 去设备取数。

    - key 决定采集结果写到 DeviceCheck 的哪个字段（CPU/内存/温度…）；
    - community 留空使用系统默认（settings.SNMP_COMMUNITY，可由 .env 覆盖）；
    - enabled=False 的指标采集任务跳过。
    """
    name = models.CharField(max_length=128, verbose_name="指标名称")
    key = models.CharField(max_length=32, choices=METRIC_KEY_CHOICES, verbose_name="对应字段")
    device_type = models.CharField(max_length=32, choices=SNMP_DEVICE_TYPE_CHOICES, blank=True, null=True,
                                   verbose_name="适用设备", help_text="留空=通用指标（所有设备）")
    oid = models.CharField(max_length=255, verbose_name="OID")
    version = models.CharField(max_length=8, choices=SNMP_VERSION_CHOICES, default="v2c",
                               verbose_name="SNMP版本")
    community = models.CharField(max_length=128, blank=True, null=True,
                                 verbose_name="团体字", help_text="留空使用系统默认")
    enabled = models.BooleanField(default=True, verbose_name="启用")
    description = models.CharField(max_length=255, blank=True, null=True, verbose_name="备注")

    class Meta:
        db_table = "net_snmp_oid"
        verbose_name = "SNMP指标配置"
        ordering = ("key", "id")
