from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("alerts", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="alertconfig",
            name="ignore_rules",
            field=models.TextField(
                blank=True,
                help_text="每行一条：完整IP、网段前缀（192.0.2.*）或设备名关键字",
                null=True,
                verbose_name="告警忽略规则",
            ),
        ),
    ]
