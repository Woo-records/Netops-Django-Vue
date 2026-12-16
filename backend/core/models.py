"""公共抽象模型。

相对原项目的两处关键改动：
1. 主键由 CharField(uuid) 改为 BigAutoField —— uuid 字符串主键会让每个二级索引膨胀
   36 字节，千万级数据下 JOIN 与索引扫描代价明显更高。
2. 审计字段与业务字段分离：BaseModel 只保留时间戳，AuditModel 才带 creator 等字段，
   日志/明细类表不再被迫背上 4 个无用字段。
"""
from django.conf import settings
from django.db import models


class BaseModel(models.Model):
    id = models.BigAutoField(primary_key=True, verbose_name="ID")
    create_datetime = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="创建时间")
    update_datetime = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        abstract = True


class AuditModel(BaseModel):
    """需要审计的业务表继承它，creator/dept 由序列化器自动写入。"""

    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        db_constraint=False,
        related_name="+",
        verbose_name="创建人",
    )
    modifier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        db_constraint=False,
        related_name="+",
        verbose_name="修改人",
    )
    dept_belong_id = models.BigIntegerField(null=True, blank=True, db_index=True, verbose_name="数据归属部门")
    description = models.CharField(max_length=200, null=True, blank=True, verbose_name="备注")

    class Meta:
        abstract = True


class EnableStatus(models.TextChoices):
    DISABLED = "0", "禁用"
    ENABLED = "1", "启用"
