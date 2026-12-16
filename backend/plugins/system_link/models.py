"""系统链接导航（内网各业务系统入口）。"""
from django.db import models

from core.models import AuditModel


class SystemLink(AuditModel):
    area = models.CharField(max_length=128, blank=True, null=True, db_index=True, verbose_name="所属区域")
    type = models.CharField(max_length=128, blank=True, null=True, verbose_name="系统类型")
    system = models.CharField(max_length=128, blank=True, null=True, verbose_name="系统名称")
    link = models.URLField(max_length=255, blank=True, null=True, verbose_name="链接地址")
    status = models.CharField(max_length=128, blank=True, null=True, verbose_name="网络状态")

    class Meta:
        db_table = "net_system_link"
        verbose_name = "系统链接"
        ordering = ("area", "type", "system")

    def __str__(self):
        return self.system or self.link or ""
