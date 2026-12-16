"""设备巡检结果（按资产）。"""
from django.db import models
from django.utils import timezone

from core.models import AuditModel
from plugins.assets.models import Asset


class DeviceCheck(AuditModel):
    asset = models.OneToOneField(Asset, on_delete=models.CASCADE, db_constraint=False, null=True, blank=True,
                                 related_name="check_result", verbose_name="设备资产")
    delay = models.CharField(max_length=128, null=True, blank=True, verbose_name="设备时延")
    uptime = models.CharField(max_length=128, null=True, blank=True, verbose_name="运行时间")
    cpu = models.CharField(max_length=128, null=True, blank=True, verbose_name="CPU利用率")
    memory = models.CharField(max_length=128, null=True, blank=True, verbose_name="内存利用率")
    temp = models.CharField(max_length=128, null=True, blank=True, verbose_name="设备温度")
    disk = models.CharField(max_length=128, null=True, blank=True, verbose_name="磁盘信息")
    power = models.CharField(max_length=128, null=True, blank=True, verbose_name="电源状态")
    fan = models.CharField(max_length=128, null=True, blank=True, verbose_name="风扇状态")
    compare = models.CharField(max_length=128, null=True, blank=True, verbose_name="配置比较")
    status = models.CharField(max_length=128, null=True, blank=True, verbose_name="巡检结论")
    remark = models.CharField(max_length=128, null=True, blank=True, verbose_name="异常原因",
                              help_text="SNMP无数据 / 数据过期 / 不可达等具体原因")
    snmp_time = models.DateTimeField(null=True, blank=True, verbose_name="SNMP采集时间")

    class Meta:
        db_table = "net_device_check"
        verbose_name = "设备巡检"
        ordering = ("status", "id")


class DeviceCheckLog(models.Model):
    # 注意：不能用 auto_now_add——它会在插入时覆盖成逐条当前时间，
    # 同一轮巡检的时间戳就不一致了；default 在显式传值时尊重传入的统一时刻
    time = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="采集时间")
    asset_name = models.CharField(max_length=128, blank=True, null=True, verbose_name="资产名称")
    ip = models.CharField(max_length=128, blank=True, null=True, db_index=True, verbose_name="管理IP")
    hostname = models.CharField(max_length=128, blank=True, null=True, verbose_name="主机名称")
    delay = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备时延")
    uptime = models.CharField(max_length=128, blank=True, null=True, verbose_name="运行时间")
    cpu = models.CharField(max_length=128, blank=True, null=True, verbose_name="CPU利用率")
    memory = models.CharField(max_length=128, blank=True, null=True, verbose_name="内存利用率")
    temp = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备温度")
    disk = models.CharField(max_length=128, blank=True, null=True, verbose_name="磁盘信息")
    power = models.CharField(max_length=128, blank=True, null=True, verbose_name="电源状态")
    fan = models.CharField(max_length=128, blank=True, null=True, verbose_name="风扇状态")
    compare = models.CharField(max_length=128, blank=True, null=True, verbose_name="配置比较")
    status = models.CharField(max_length=128, blank=True, null=True, verbose_name="巡检结论")
    remark = models.CharField(max_length=128, blank=True, null=True, verbose_name="异常原因",
                              help_text="不可达 / SNMP不可达 / 指标空值 / 阈值等具体原因")

    class Meta:
        db_table = "net_device_check_log"
        verbose_name = "设备巡检记录"
        ordering = ("-time",)
