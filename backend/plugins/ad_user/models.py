"""AD 账号总表（域控同步过来的只读镜像）。"""
from django.db import models


class AdUser(models.Model):
    name = models.CharField(max_length=100, blank=True, null=True, verbose_name="用户名")
    sAMAccountName = models.CharField(max_length=100, blank=True, null=True, db_index=True,
                                      verbose_name="账号")
    employeeNumber = models.CharField(max_length=100, blank=True, null=True, verbose_name="工号")
    mail = models.EmailField(max_length=100, blank=True, null=True, verbose_name="邮箱")
    mobile = models.CharField(max_length=100, blank=True, null=True, verbose_name="电话")
    distinguishedName = models.CharField(max_length=255, blank=True, null=True, verbose_name="组织架构")
    userAccountControl = models.CharField(max_length=100, blank=True, null=True, verbose_name="账号属性")
    is_haiwai = models.BooleanField(default=False, verbose_name="是否海外用户")
    passwd_active_days = models.IntegerField(null=True, blank=True, verbose_name="密码剩余天数")
    pwdLastSet = models.CharField(max_length=100, blank=True, null=True, verbose_name="密码修改时间")
    whenCreated = models.CharField(max_length=100, blank=True, null=True, verbose_name="账号创建时间")
    update_datetime = models.DateTimeField(auto_now=True, verbose_name="同步时间")

    class Meta:
        db_table = "ad_user"
        verbose_name = "AD账号"
        ordering = ("passwd_active_days", "sAMAccountName")
        indexes = [models.Index(fields=["sAMAccountName"], name="idx_ad_sam")]

    def __str__(self):
        return self.sAMAccountName or ""
