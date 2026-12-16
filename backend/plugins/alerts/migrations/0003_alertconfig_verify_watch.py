"""告警前复检 + 告警后跟踪探测配置项。

ICMP 单轮探测在无线漫游、交换机 CPU 抖动时会把在线设备判成不可达，
所以推送前再确认两轮；告警发出后按跟踪间隔持续探测，设备恢复后立刻
发恢复通知，不必等下一轮定时巡检（间隔可能是 6 分钟甚至 60 分钟）。
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("alerts", "0002_alertconfig_ignore_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="alertconfig",
            name="verify_before_send",
            field=models.BooleanField(
                default=True,
                help_text="离线告警推送前再探测两轮，确认仍不可达才发送",
                verbose_name="告警前复检"),
        ),
        migrations.AddField(
            model_name="alertconfig",
            name="watch_interval_minutes",
            field=models.IntegerField(
                default=2,
                help_text="离线告警发出后按此间隔持续探测，恢复立即通知",
                verbose_name="告警后跟踪间隔(分钟)"),
        ),
    ]
