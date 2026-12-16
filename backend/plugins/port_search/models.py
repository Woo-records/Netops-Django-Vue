"""端口搜索：按 IP/MAC 定位接入交换机与端口。"""
from django.db import models

from core.models import AuditModel


class PortSearch(AuditModel):
    type = models.CharField(max_length=128, blank=True, null=True, verbose_name="查找类型")
    ip_or_mac = models.CharField(max_length=128, blank=True, null=True, db_index=True, verbose_name="查找对象")
    floor = models.CharField(max_length=128, blank=True, null=True, verbose_name="所属楼层")
    mac = models.CharField(max_length=128, blank=True, null=True, verbose_name="MAC地址")
    hostname = models.CharField(max_length=255, blank=True, null=True, verbose_name="交换机名称")
    ip = models.CharField(max_length=128, blank=True, null=True, verbose_name="交换机IP")
    port = models.CharField(max_length=128, blank=True, null=True, verbose_name="交换机端口")
    status = models.CharField(max_length=128, blank=True, null=True, verbose_name="查找结果")

    class Meta:
        db_table = "net_port_search"
        verbose_name = "端口搜索"
        ordering = ("-id",)

    def __str__(self):
        return f"{self.ip_or_mac} -> {self.ip}:{self.port}"
