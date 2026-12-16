from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("assets", "0006_asset_asset_state"),
    ]

    operations = [
        migrations.AddField(
            model_name="asset",
            name="backup_exempt",
            field=models.BooleanField(db_index=True, default=False, verbose_name="免配置备份"),
        ),
    ]
