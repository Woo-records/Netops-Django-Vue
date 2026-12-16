from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("haiwai", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="haiwaiuser",
            name="last_logon",
            field=models.DateTimeField(blank=True, null=True, verbose_name="最近活跃时间"),
        ),
    ]
