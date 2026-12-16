from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("aduser_mgt", "0004_lockout_sync_time"),
    ]

    operations = [
        migrations.AddField(
            model_name="adusermgt",
            name="email",
            field=models.CharField(blank=True, db_index=True, help_text="域控 mail 属性，密码到期提醒发到这里",
                                   max_length=255, null=True, verbose_name="邮箱"),
        ),
        migrations.CreateModel(
            name="AdMailConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("enabled", models.BooleanField(default=False, verbose_name="密码到期邮件提醒")),
                ("send_time", models.CharField(default="16:00", max_length=5,
                                               verbose_name="每天发送时间")),
                ("days_ladder", models.CharField(default="1,3,7,15", max_length=64,
                                                 verbose_name="提醒档位(天)",
                                                 help_text="密码剩余这些天数时发提醒，逗号分隔")),
                ("subject", models.CharField(default="⚠️域账号/电脑账号密码过期提醒", max_length=128,
                                             verbose_name="邮件标题")),
                ("portal_url", models.CharField(blank=True,
                                                default="",
                                                max_length=255, verbose_name="自助改密地址")),
                ("backup_url", models.CharField(
                    blank=True,
                    default="",
                    max_length=255, verbose_name="备用改密地址")),
                ("guide_url", models.CharField(
                    blank=True,
                    default="",
                    max_length=255, verbose_name="修改步骤说明链接")),
                ("smtp_host", models.CharField(blank=True, default="smtp.example.com", max_length=128,
                                               verbose_name="SMTP服务器")),
                ("smtp_port", models.IntegerField(default=587, verbose_name="SMTP端口")),
                ("smtp_user", models.CharField(blank=True, max_length=128, null=True,
                                               verbose_name="发件账号")),
                ("smtp_password", models.CharField(blank=True, max_length=255, null=True,
                                                   verbose_name="发件密码/授权码")),
                ("smtp_use_ssl", models.BooleanField(default=False, verbose_name="使用SSL(465)",
                                                     help_text="关闭则用 STARTTLS(587)")),
                ("sender_name", models.CharField(blank=True, default="IT服务台", max_length=64,
                                                 verbose_name="发件人显示名")),
                ("test_email", models.CharField(blank=True, max_length=255, null=True,
                                                verbose_name="测试收件邮箱",
                                                help_text="点「发送测试邮件」时默认发给它")),
                ("skip_never_expire", models.BooleanField(default=True,
                                                          verbose_name="跳过永不过期账号")),
                ("only_enabled", models.BooleanField(default=True, verbose_name="只提醒启用中的账号")),
                ("last_run_at", models.DateTimeField(blank=True, null=True, verbose_name="上次执行时间")),
                ("last_result", models.TextField(blank=True, null=True, verbose_name="上次执行结果")),
            ],
            options={
                "verbose_name": "AD密码到期邮件配置",
                "db_table": "net_ad_mail_config",
            },
        ),
    ]
