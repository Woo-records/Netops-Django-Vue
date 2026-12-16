from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("config_backup", "0002_remove_configbackup_address_configbackup_asset_and_more"),
    ]

    operations = [
        # 失败原因（netmiko 异常）远超 32 字符，原来入库直接 DataError，整批都停在「备份中」
        migrations.AlterField(
            model_name="configbackup",
            name="status",
            field=models.CharField(blank=True, max_length=255, null=True, verbose_name="备份状态"),
        ),
        migrations.AlterField(
            model_name="configbackuplog",
            name="status",
            field=models.CharField(blank=True, max_length=255, null=True, verbose_name="结果"),
        ),
    ]
