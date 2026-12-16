"""外网线路台账。"""
from django.db import models

from core.models import AuditModel


class InternetLine(AuditModel):
    location = models.CharField(max_length=255, blank=True, null=True, db_index=True, verbose_name="位置")
    provider = models.CharField(max_length=255, blank=True, null=True, verbose_name="运营商")
    bandwidth = models.CharField(max_length=255, blank=True, null=True, verbose_name="带宽")
    number = models.CharField(max_length=255, blank=True, null=True, verbose_name="线路号")
    ip_segment = models.CharField(max_length=255, blank=True, null=True, verbose_name="网段")
    gateway = models.CharField(max_length=255, blank=True, null=True, verbose_name="网关")
    ip_available = models.CharField(max_length=255, blank=True, null=True, verbose_name="可用IP")
    local_ip = models.CharField(max_length=255, blank=True, null=True, verbose_name="本端互联IP")
    delay = models.CharField(max_length=255, blank=True, null=True, verbose_name="互联IP延时")
    contact = models.CharField(max_length=255, blank=True, null=True, verbose_name="联系人")
    status = models.CharField(max_length=255, blank=True, null=True, verbose_name="线路状态")

    class Meta:
        db_table = "net_internet_line"
        verbose_name = "外网线路"
        ordering = ("location", "provider")

    def __str__(self):
        return f"{self.location}-{self.provider}"
