from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("aduser_mgt", "0003_adusermgt_haiwai_vpn_adusermgt_org_path"),
    ]

    operations = [
        migrations.AddField(
            model_name="adusermgt",
            name="lockout_time",
            field=models.DateTimeField(blank=True, null=True, verbose_name="账号锁定时间"),
        ),
        migrations.AddField(
            model_name="adusermgt",
            name="sync_time",
            field=models.DateTimeField(blank=True, null=True, verbose_name="域数据同步时间"),
        ),
    ]
