from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("assets", "0002_asset_type_camera"),
    ]

    operations = [
        # 堆叠设备：一个管理 IP 对应多个成员序列号，sn / mgmt_ip 不再唯一
        migrations.AlterField(
            model_name="asset",
            name="sn",
            field=models.CharField(blank=True, max_length=128, null=True, verbose_name="序列号"),
        ),
        migrations.AlterField(
            model_name="asset",
            name="mgmt_ip",
            field=models.CharField(blank=True, db_index=True, max_length=64, null=True,
                                   verbose_name="管理IP"),
        ),
    ]
