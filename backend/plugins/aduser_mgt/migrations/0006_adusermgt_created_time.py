from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("aduser_mgt", "0005_admailconfig_adusermgt_email"),
    ]

    operations = [
        migrations.AddField(
            model_name="adusermgt",
            name="created_time",
            field=models.DateTimeField(
                blank=True, null=True, verbose_name="账号创建时间",
                help_text="域控 whenCreated 属性，即账号在 AD 里真正的创建时间；"
                          "取不到时留空，不用同步时间冒充"),
        ),
    ]
