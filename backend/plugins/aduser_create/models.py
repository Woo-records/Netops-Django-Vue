"""账号创建申请单（记录谁给哪个供应商开了什么账号）。"""
from django.db import models

from core.models import AuditModel


class AdUserCreate(AuditModel):
    company = models.CharField(max_length=64, verbose_name="供应商OU")
    name = models.CharField(max_length=32, null=True, blank=True, verbose_name="姓名")
    mobile = models.CharField(max_length=32, null=True, blank=True, verbose_name="移动电话")
    account = models.CharField(max_length=32, unique=True, null=True, blank=True, verbose_name="账号")
    password = models.CharField(max_length=128, null=True, blank=True, verbose_name="初始密码")
    expire = models.DateField(null=True, blank=True, verbose_name="有效期",
                              help_text="留空表示永久")
    expire_months = models.IntegerField(null=True, blank=True, verbose_name="有效期（月）",
                                        help_text="按 3/6/12 个月自动算到期日；留空表示永久")
    security_group = models.CharField(max_length=255, null=True, blank=True, verbose_name="安全组",
                                      help_text="要加入的域安全组，多个用逗号分隔；留空则用供应商默认 VPN 组")
    group = models.CharField(max_length=255, null=True, blank=True, verbose_name="VPN组")
    partner = models.CharField(max_length=32, null=True, blank=True, verbose_name="对接人")
    status = models.CharField(max_length=32, null=True, blank=True, default="待创建", verbose_name="账号状态")

    class Meta:
        db_table = "ad_user_create"
        verbose_name = "账号创建"
        ordering = ("-id",)

    def __str__(self):
        return f"{self.account} {self.company}"
