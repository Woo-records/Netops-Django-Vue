from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("system", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="operationlog",
            name="detail",
            field=models.TextField(blank=True, default="", verbose_name="错误详情"),
        ),
    ]
