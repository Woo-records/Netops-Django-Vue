"""物联网台账：地址对象 + 接入位置。"""
from django.db import models

from core.models import AuditModel
from plugins.address_object.models import AddressObject


class WuLianTaiZhang(AuditModel):
    address = models.OneToOneField(AddressObject, on_delete=models.PROTECT, blank=True, null=True,
                                   db_constraint=False, to_field="ip", verbose_name="IP地址")
    device_mac = models.CharField(max_length=100, blank=True, null=True, verbose_name="MAC地址")
    switch_ip = models.CharField(max_length=100, blank=True, null=True, verbose_name="交换机IP")
    switch_hostname = models.CharField(max_length=100, blank=True, null=True, verbose_name="交换机名称")
    switch_port = models.CharField(max_length=100, blank=True, null=True, verbose_name="交换机端口")
    status = models.CharField(max_length=100, blank=True, null=True, verbose_name="检测状态")

    class Meta:
        db_table = "net_wulian_taizhang"
        verbose_name = "物联网台账"
        ordering = ("id",)

    def __str__(self):
        return f"{self.address_id} {self.switch_port or ''}"
