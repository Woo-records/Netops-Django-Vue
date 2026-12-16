"""账号管理（合作伙伴/VPN 账号汇总）。"""
from django.db import models


class AdUserMgt(models.Model):
    partner = models.CharField(max_length=255, blank=True, null=True, db_index=True, verbose_name="合作伙伴")
    username = models.CharField(max_length=255, blank=True, null=True, verbose_name="用户名")
    mobile = models.CharField(max_length=255, blank=True, null=True, verbose_name="移动电话")
    email = models.CharField(max_length=255, blank=True, null=True, db_index=True,
                             verbose_name="邮箱", help_text="域控 mail 属性，密码到期提醒发到这里")
    account = models.CharField(max_length=255, blank=True, null=True, db_index=True, verbose_name="账号")
    account_organization = models.CharField(max_length=255, blank=True, null=True, verbose_name="账号组织")
    account_control = models.CharField(max_length=32, blank=True, null=True, verbose_name="账号属性")
    account_status = models.CharField(max_length=32, blank=True, null=True, verbose_name="账号状态")
    account_expires = models.CharField(max_length=255, blank=True, null=True, verbose_name="账号有效期")
    account_vpn_group = models.CharField(max_length=255, blank=True, null=True, verbose_name="所属VPN组")
    haiwai_vpn = models.CharField(max_length=255, blank=True, null=True, verbose_name="海外VPN组",
                                  help_text="memberOf 里含海外 VPN 组关键字的安全组，空=未开通海外VPN")
    org_path = models.CharField(max_length=255, blank=True, null=True, verbose_name="组织架构",
                                help_text="DN 里的 OU 链，如 总部/事业部/部门")
    account_description = models.CharField(max_length=255, blank=True, null=True, verbose_name="账号描述")
    last_logon = models.DateTimeField(blank=True, null=True, verbose_name="最近登录时间")
    lockout_time = models.DateTimeField(blank=True, null=True, verbose_name="账号锁定时间")
    sync_time = models.DateTimeField(blank=True, null=True, verbose_name="域数据同步时间")
    created_time = models.DateTimeField(blank=True, null=True, verbose_name="账号创建时间",
                                         help_text="域控 whenCreated 属性，即账号在 AD 里真正的创建时间；取不到时留空，不用同步时间冒充")
    pwd_expire_days = models.IntegerField(blank=True, null=True, verbose_name="密码剩余过期天数")
    update_datetime = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "ad_user_mgt"
        verbose_name = "账号管理"
        ordering = ("-id",)

    def __str__(self):
        return self.account or ""


class AdMailConfig(models.Model):
    """AD 账号密码到期邮件提醒（单行，pk=1，首次读取自动建行）。

    页面上可改时间 / 档位 / 正文抬头 / SMTP，改完下一分钟生效，不用改代码重启。
    密码只存库不返回明文（读取时给 ******），与告警邮件同一套习惯。
    """

    enabled = models.BooleanField(default=False, verbose_name="密码到期邮件提醒")
    send_time = models.CharField(max_length=5, default="16:00", verbose_name="每天发送时间")
    days_ladder = models.CharField(max_length=64, default="1,3,7,15",
                                   verbose_name="提醒档位(天)",
                                   help_text="密码剩余这些天数时发提醒，逗号分隔")
    subject = models.CharField(max_length=128, default="⚠️域账号/电脑账号密码过期提醒",
                               verbose_name="邮件标题")
    # 正文里的替换文案与链接，页面可改；不填用默认
    # 链接属于"环境信息"，不再写死在代码里：默认空，由页面配置或
    # settings.AD_MAIL_*_URL（.env）提供。见 mailer.render_body()。
    portal_url = models.CharField(max_length=255, default="",
                                  blank=True, verbose_name="自助改密地址")
    backup_url = models.CharField(
        max_length=255, default="",
        blank=True, verbose_name="备用改密地址")
    guide_url = models.CharField(
        max_length=255, default="",
        blank=True, verbose_name="修改步骤说明链接")
    smtp_host = models.CharField(max_length=128, default="smtp.example.com", blank=True,
                                 verbose_name="SMTP服务器")
    smtp_port = models.IntegerField(default=587, verbose_name="SMTP端口")
    smtp_user = models.CharField(max_length=128, blank=True, null=True, verbose_name="发件账号")
    smtp_password = models.CharField(max_length=255, blank=True, null=True,
                                     verbose_name="发件密码/授权码")
    smtp_use_ssl = models.BooleanField(default=False, verbose_name="使用SSL(465)",
                                       help_text="关闭则用 STARTTLS(587)")
    sender_name = models.CharField(max_length=64, default="IT服务台", blank=True,
                                   verbose_name="发件人显示名")
    test_email = models.CharField(max_length=255, blank=True, null=True,
                                  verbose_name="测试收件邮箱",
                                  help_text="点「发送测试邮件」时默认发给它")
    skip_never_expire = models.BooleanField(default=True, verbose_name="跳过永不过期账号")
    only_enabled = models.BooleanField(default=True, verbose_name="只提醒启用中的账号")
    last_run_at = models.DateTimeField(blank=True, null=True, verbose_name="上次执行时间")
    last_result = models.TextField(blank=True, null=True, verbose_name="上次执行结果")

    class Meta:
        db_table = "net_ad_mail_config"
        verbose_name = "AD密码到期邮件配置"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def ladder(self):
        """把 '1,3,7,15' 解析成 [1,3,7,15]，非法项丢弃。"""
        result = []
        for part in str(self.days_ladder or "").replace("，", ",").split(","):
            part = part.strip()
            if part.isdigit():
                value = int(part)
                if 0 <= value <= 365 and value not in result:
                    result.append(value)
        return sorted(result) or [1, 3, 7, 15]
