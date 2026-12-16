"""网络设备台账。"""
from django.db import models

from core.models import AuditModel


class NetworkDevice(AuditModel):
    device_area = models.CharField(max_length=255, blank=True, null=True, db_index=True, verbose_name="所属区域")
    device_type = models.CharField(max_length=255, blank=True, null=True, verbose_name="设备类型")
    device_vendor = models.CharField(max_length=255, blank=True, null=True, verbose_name="设备厂商")
    device_model = models.CharField(max_length=255, blank=True, null=True, verbose_name="设备型号")
    device_sn = models.CharField(max_length=255, blank=True, null=True, verbose_name="设备序列号")
    device_status = models.CharField(max_length=255, blank=True, null=True, verbose_name="设备状态")
    device_ip = models.CharField(max_length=255, unique=True, blank=True, null=True, verbose_name="设备IP")
    device_delay = models.CharField(max_length=255, blank=True, null=True, verbose_name="设备延时")
    device_location = models.CharField(max_length=255, blank=True, null=True, verbose_name="设备位置")
    is_online = models.CharField(max_length=255, blank=True, null=True, verbose_name="在线状态")
    online_time = models.CharField(max_length=255, blank=True, null=True, verbose_name="最近在线时间")

    class Meta:
        db_table = "net_network_device"
        verbose_name = "网络设备"
        ordering = ("device_area", "device_status", "device_type", "device_ip")

    def __str__(self):
        return f"{self.device_ip} {self.device_model or ''}"
