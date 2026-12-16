from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("aduser_create", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="adusercreate",
            name="expire_months",
            field=models.IntegerField(blank=True, null=True, verbose_name="有效期（月）",
                                      help_text="按 3/6/12 个月自动算到期日；留空表示永久"),
        ),
        migrations.AddField(
            model_name="adusercreate",
            name="security_group",
            field=models.CharField(blank=True, max_length=128, null=True, verbose_name="安全组",
                                   help_text="要加入的域安全组；留空则用供应商默认 VPN 组"),
        ),
        migrations.AlterField(
            model_name="adusercreate",
            name="expire",
            field=models.DateField(blank=True, null=True, verbose_name="有效期",
                                   help_text="留空表示永久"),
        ),
        migrations.AlterField(
            model_name="adusercreate",
            name="group",
            field=models.CharField(blank=True, max_length=128, null=True, verbose_name="VPN组"),
        ),
    ]
