"""供应商与 VPN 组对应关系。"""
from django.db import models

from core.models import AuditModel


class Supplier(AuditModel):
    name = models.CharField(max_length=128, blank=True, null=True, db_index=True, verbose_name="供应商")
    distinguishedName = models.CharField(max_length=255, blank=True, null=True, verbose_name="组织单位")
    vpnGroup = models.CharField(max_length=128, blank=True, null=True, verbose_name="VPN组")
    vpnGroupDN = models.CharField(max_length=255, blank=True, null=True, verbose_name="VPN组架构")

    class Meta:
        db_table = "ad_supplier"
        verbose_name = "供应商管理"
        ordering = ("name",)

    def __str__(self):
        return self.name or ""
