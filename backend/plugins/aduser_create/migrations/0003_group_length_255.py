from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("aduser_create", "0002_security_group_expire_months"),
    ]

    operations = [
        migrations.AlterField(
            model_name="adusercreate",
            name="security_group",
            field=models.CharField(blank=True, max_length=255, null=True, verbose_name="安全组",
                                   help_text="要加入的域安全组，多个用逗号分隔；留空则用供应商默认 VPN 组"),
        ),
        migrations.AlterField(
            model_name="adusercreate",
            name="group",
            field=models.CharField(blank=True, max_length=255, null=True, verbose_name="VPN组"),
        ),
    ]
