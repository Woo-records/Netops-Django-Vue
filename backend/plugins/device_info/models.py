"""设备基础信息：所有"地址对象 / 巡检 / 监控"都挂在这张台账上。"""
from django.db import models

from core.models import AuditModel


class DeviceInfo(AuditModel):
    area = models.CharField(max_length=128, blank=True, null=True, db_index=True, verbose_name="所属区域")
    category = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备类别")
    attribute = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备属性")
    type = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备类型")
    vendor = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备厂商")
    model = models.CharField(max_length=128, blank=True, null=True, verbose_name="设备型号")
    sn = models.CharField(max_length=255, unique=True, blank=True, null=True, verbose_name="设备序列号")
    status = models.CharField(max_length=32, blank=True, null=True, default="-", verbose_name="设备状态")
    ip = models.CharField(max_length=128, blank=True, null=True, db_index=True, default="-", verbose_name="管理地址")
    hostname = models.CharField(max_length=128, blank=True, null=True, default="-", verbose_name="主机名称")

    class Meta:
        db_table = "net_device_info"
        verbose_name = "设备信息"
        ordering = ("area", "category", "type", "sn")
        indexes = [models.Index(fields=["area", "type"], name="idx_devinfo_area_type")]

    def __str__(self):
        return f"{self.hostname}({self.sn})"
