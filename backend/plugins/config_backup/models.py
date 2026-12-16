"""配置备份结果（按资产）。"""
from django.db import models

from core.models import AuditModel
from plugins.assets.models import Asset


class ConfigBackup(AuditModel):
    asset = models.OneToOneField(Asset, on_delete=models.CASCADE, db_constraint=False, null=True, blank=True,
                                 related_name="backup", verbose_name="设备资产")
    path = models.CharField(max_length=255, blank=True, null=True, verbose_name="备份目录")
    filename = models.CharField(max_length=255, blank=True, null=True, verbose_name="配置文件名")
    status = models.CharField(max_length=255, blank=True, null=True, verbose_name="备份状态")

    class Meta:
        db_table = "net_config_backup"
        verbose_name = "配置备份"
        ordering = ("status", "id")


class ConfigBackupLog(models.Model):
    time = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="备份时间")
    asset_name = models.CharField(max_length=128, blank=True, null=True, verbose_name="资产名称")
    ip = models.CharField(max_length=64, blank=True, null=True, db_index=True, verbose_name="管理IP")
    hostname = models.CharField(max_length=255, blank=True, null=True, verbose_name="主机名称")
    filename = models.CharField(max_length=255, blank=True, null=True, verbose_name="配置文件名")
    status = models.CharField(max_length=255, blank=True, null=True, verbose_name="结果")

    class Meta:
        db_table = "net_config_backup_log"
        verbose_name = "配置备份记录"
        ordering = ("-time",)


class ConfigBackupSchedule(models.Model):
    """配置备份的定时任务设置（单行）：页面可改，beat 每分钟滴答判断。"""

    enabled = models.BooleanField(default=False, verbose_name="启用定时备份")
    mode = models.CharField(max_length=16, default="daily",
                            choices=(("daily", "每天"), ("interval", "每隔N天"),
                                     ("weekly", "每周指定星期")),
                            verbose_name="执行方式")
    interval_days = models.IntegerField(default=3, verbose_name="每隔几天")
    weekdays = models.CharField(max_length=32, default="1",
                                verbose_name="每周执行日（1=周一…7=周日，逗号分隔）")
    hour = models.IntegerField(default=2, verbose_name="开始时间（时）")
    minute = models.IntegerField(default=0, verbose_name="开始时间（分）")
    scope = models.CharField(max_length=16, default="in_use",
                             choices=(("in_use", "只在用设备"), ("all", "全部设备")),
                             verbose_name="备份范围")
    retention_days = models.IntegerField(default=30, verbose_name="保留天数")
    last_run = models.DateTimeField(blank=True, null=True, verbose_name="上次执行时间")

    class Meta:
        db_table = "net_config_backup_schedule"
        verbose_name = "配置备份定时设置"

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj
