from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("assets", "0003_remove_asset_unique_sn_ip"),
    ]

    operations = [
        # 选项文案简化：防火墙/安全设备 → 防火墙（旧的 firewall 代码不变，已有数据不受影响）
        migrations.AlterField(
            model_name="asset",
            name="asset_type",
            field=models.CharField(
                choices=[
                    ("switch", "交换机"),
                    ("router", "路由器"),
                    ("firewall", "防火墙"),
                    ("ac", "无线控制器"),
                    ("ap", "无线AP"),
                    ("camera", "监控摄像头"),
                    ("iot", "物联网设备"),
                    ("server", "服务器"),
                    ("other", "其他"),
                ],
                db_index=True,
                default="switch",
                max_length=20,
                verbose_name="资产类型",
            ),
        ),
    ]
