"""网段管理。"""
from django.db import models

from core.models import AuditModel

OFFICE_CHOICES = (
    (1, "办公区 A"),
    (2, "办公区 B"),
    (3, "办公区 C"),
    (4, "办公区 D"),
    (5, "办公区 E"),
    (6, "办公区 F"),
    (7, "办公区 G"),
)


class WangDuan(AuditModel):
    type = models.IntegerField(choices=OFFICE_CHOICES, default=1, verbose_name="办公区")
    network = models.CharField(max_length=100, blank=True, null=True, db_index=True, verbose_name="网段地址")
    name = models.CharField(max_length=100, blank=True, null=True, verbose_name="网段用途")
    gateway = models.CharField(max_length=100, blank=True, null=True, verbose_name="网关地址")
    vlan = models.CharField(max_length=40, blank=True, null=True, verbose_name="所属VLAN")
    device = models.CharField(max_length=150, blank=True, null=True, verbose_name="网段范围")

    class Meta:
        db_table = "net_wangduan"
        verbose_name = "网段管理"
        ordering = ("network",)

    def __str__(self):
        return f"{self.network} {self.name or ''}"
