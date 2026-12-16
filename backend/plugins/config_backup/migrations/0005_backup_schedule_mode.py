from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("config_backup", "0004_configbackupschedule"),
    ]

    operations = [
        migrations.AddField(
            model_name="configbackupschedule",
            name="mode",
            field=models.CharField(choices=[("daily", "每天"), ("interval", "每隔N天"),
                                            ("weekly", "每周指定星期")],
                                   default="daily", max_length=16, verbose_name="执行方式"),
        ),
        migrations.AddField(
            model_name="configbackupschedule",
            name="interval_days",
            field=models.IntegerField(default=3, verbose_name="每隔几天"),
        ),
        migrations.AddField(
            model_name="configbackupschedule",
            name="weekdays",
            field=models.CharField(default="1", max_length=32,
                                   verbose_name="每周执行日（1=周一…7=周日，逗号分隔）"),
        ),
    ]
