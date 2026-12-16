from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("config_backup", "0003_status_length"),
    ]

    operations = [
        migrations.CreateModel(
            name="ConfigBackupSchedule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("enabled", models.BooleanField(default=False, verbose_name="启用定时备份")),
                ("hour", models.IntegerField(default=2, verbose_name="开始时间（时）")),
                ("minute", models.IntegerField(default=0, verbose_name="开始时间（分）")),
                ("scope", models.CharField(choices=[("in_use", "只在用设备"), ("all", "全部设备")],
                                           default="in_use", max_length=16, verbose_name="备份范围")),
                ("retention_days", models.IntegerField(default=30, verbose_name="保留天数")),
                ("last_run", models.DateTimeField(blank=True, null=True, verbose_name="上次执行时间")),
            ],
            options={"db_table": "net_config_backup_schedule", "verbose_name": "配置备份定时设置"},
        ),
    ]
