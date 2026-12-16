"""地址对象：IP 维度的资产视图，同时是巡检/监控/备份的挂载点。"""
from django.db import models

from core.models import AuditModel
from plugins.device_info.models import DeviceInfo


class AddressObject(AuditModel):
    ip = models.GenericIPAddressField(max_length=128, unique=True, blank=True, null=True,
                                      verbose_name="IP地址")
    hostname = models.CharField(max_length=128, unique=True, blank=True, null=True, verbose_name="主机名称")
    used_status = models.CharField(max_length=32, blank=True, null=True, default="启用", verbose_name="启用状态")
    delay = models.CharField(max_length=32, blank=True, null=True, default="-", verbose_name="网络延时")
    online_status = models.CharField(max_length=32, blank=True, null=True, default="-", verbose_name="在线状态")
    last_time = models.CharField(max_length=32, blank=True, null=True, default="-", verbose_name="最后在线时间")
    device = models.OneToOneField(DeviceInfo, on_delete=models.PROTECT, null=True, blank=True,
                                  db_constraint=False, to_field="sn", verbose_name="设备信息")

    class Meta:
        db_table = "net_address_object"
        verbose_name = "地址对象"
        ordering = ("ip",)
        indexes = [models.Index(fields=["used_status", "online_status"], name="idx_addr_status")]

    def __str__(self):
        return f"{self.ip} {self.hostname or ''}"
