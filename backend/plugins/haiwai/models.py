"""海外账号开通记录。"""
from django.db import models

from core.models import AuditModel


class HaiWaiUser(AuditModel):
    name = models.CharField(max_length=100, blank=True, null=True, verbose_name="用户名")
    sAMAccountName = models.CharField(max_length=100, blank=True, null=True, db_index=True, verbose_name="账号")
    mail = models.EmailField(max_length=100, blank=True, null=True, verbose_name="邮箱")
    distinguishedName = models.CharField(max_length=255, blank=True, null=True, verbose_name="组织架构")
    vpnGroup = models.CharField(max_length=100, blank=True, null=True, verbose_name="VPN组")
    last_logon = models.DateTimeField(blank=True, null=True, verbose_name="最近活跃时间")
    status = models.CharField(max_length=100, blank=True, null=True, default="待开通", verbose_name="开通状态")

    class Meta:
        db_table = "ad_haiwai"
        verbose_name = "海外开通"
        ordering = ("-id",)

    def __str__(self):
        return self.sAMAccountName or ""
