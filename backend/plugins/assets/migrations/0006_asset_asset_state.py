from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("assets", "0005_alter_asset_asset_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="asset",
            name="asset_state",
            field=models.CharField(
                choices=[("in_use", "在用"), ("suspended", "临停"), ("idle", "闲置"), ("scrapped", "报废")],
                db_index=True,
                default="in_use",
                max_length=16,
                verbose_name="资产状态",
            ),
        ),
    ]
