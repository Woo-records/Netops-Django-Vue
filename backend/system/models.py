"""系统管理模型：用户 / 角色 / 菜单 / 部门 / 字典 / 日志。

相对原项目：
- 去掉了 Post（岗位）表：实际只在用户表单里挂个空关系，没有任何业务用到。
- Menu 去掉 isautopm / is_link 等前端用不到或可由 component 推断的字段。
- 主键统一 BigAutoField，User 不再自定义 uuid 主键。
"""
from django.contrib.auth.models import AbstractUser
from django.db import models

from core.models import AuditModel, BaseModel

STATUS_CHOICES = (("0", "禁用"), ("1", "启用"))
GENDER_CHOICES = ((0, "女"), (1, "男"))
METHOD_CHOICES = ((0, "GET"), (1, "POST"), (2, "PUT"), (3, "DELETE"))


class Dept(BaseModel):
    name = models.CharField(max_length=64, verbose_name="部门名称")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE,
                               db_constraint=False, related_name="children", verbose_name="上级部门")
    sort = models.IntegerField(default=1, verbose_name="排序")
    owner = models.CharField(max_length=32, null=True, blank=True, verbose_name="负责人")
    phone = models.CharField(max_length=32, null=True, blank=True, verbose_name="联系电话")
    status = models.CharField(max_length=1, choices=STATUS_CHOICES, default="1", verbose_name="状态")

    class Meta:
        db_table = "sys_dept"
        verbose_name = "部门"
        ordering = ("sort", "id")


class Role(BaseModel):
    DATA_SCOPE_CHOICES = (
        (0, "仅本人"),
        (1, "本部门"),
        (2, "本部门及以下"),
        (3, "全部数据"),
        (4, "自定义部门"),
    )
    name = models.CharField(max_length=64, verbose_name="角色名称")
    key = models.CharField(max_length=64, unique=True, verbose_name="权限标识")
    sort = models.IntegerField(default=1, verbose_name="排序")
    status = models.CharField(max_length=1, choices=STATUS_CHOICES, default="1", verbose_name="状态")
    data_range = models.SmallIntegerField(default=0, choices=DATA_SCOPE_CHOICES, verbose_name="数据权限范围")
    dept = models.ManyToManyField(Dept, blank=True, db_constraint=False, verbose_name="自定义数据权限部门")
    menu = models.ManyToManyField("Menu", blank=True, db_constraint=False, verbose_name="关联菜单")
    permission = models.ManyToManyField("MenuButton", blank=True, db_constraint=False,
                                        verbose_name="关联接口权限")
    description = models.CharField(max_length=200, null=True, blank=True, verbose_name="备注")

    class Meta:
        db_table = "sys_role"
        verbose_name = "角色"
        ordering = ("sort", "id")


class Menu(BaseModel):
    name = models.CharField(max_length=64, verbose_name="菜单名称")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE,
                               db_constraint=False, related_name="children", verbose_name="上级菜单")
    icon = models.CharField(max_length=64, null=True, blank=True, verbose_name="图标")
    sort = models.IntegerField(default=1, verbose_name="排序")
    path = models.CharField(max_length=128, null=True, blank=True, verbose_name="路由地址")
    component = models.CharField(max_length=128, null=True, blank=True, verbose_name="前端组件")
    component_name = models.CharField(max_length=64, null=True, blank=True, verbose_name="组件名称")
    visible = models.BooleanField(default=True, verbose_name="是否显示")
    cache = models.BooleanField(default=False, verbose_name="是否缓存")
    is_link = models.BooleanField(default=False, verbose_name="是否外链")
    status = models.CharField(max_length=1, choices=STATUS_CHOICES, default="1", verbose_name="状态")

    class Meta:
        db_table = "sys_menu"
        verbose_name = "菜单"
        ordering = ("sort", "id")


class MenuButton(BaseModel):
    menu = models.ForeignKey(Menu, on_delete=models.CASCADE, db_constraint=False,
                             related_name="buttons", verbose_name="所属菜单")
    name = models.CharField(max_length=64, verbose_name="按钮名称")
    value = models.CharField(max_length=64, verbose_name="权限标识")
    api = models.CharField(max_length=200, verbose_name="接口地址", help_text="支持 {id} 占位")
    method = models.SmallIntegerField(default=0, choices=METHOD_CHOICES, verbose_name="请求方法")

    class Meta:
        db_table = "sys_menu_button"
        verbose_name = "菜单权限"
        unique_together = (("menu", "value"),)


class Dictionary(BaseModel):
    name = models.CharField(max_length=100, verbose_name="字典名称")
    code = models.CharField(max_length=100, unique=True, verbose_name="字典编码")
    status = models.CharField(max_length=1, choices=STATUS_CHOICES, default="1", verbose_name="状态")
    description = models.CharField(max_length=200, null=True, blank=True, verbose_name="备注")

    class Meta:
        db_table = "sys_dictionary"
        verbose_name = "字典"
        ordering = ("id",)


class DictionaryItem(BaseModel):
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name="items",
                                   verbose_name="所属字典")
    label = models.CharField(max_length=100, verbose_name="显示名称")
    value = models.CharField(max_length=100, verbose_name="实际值")
    sort = models.IntegerField(default=1, verbose_name="排序")
    status = models.CharField(max_length=1, choices=STATUS_CHOICES, default="1", verbose_name="状态")

    class Meta:
        db_table = "sys_dictionary_item"
        verbose_name = "字典项"
        ordering = ("sort", "id")


class User(AbstractUser):
    """复用 AbstractUser 的认证能力，只补充业务字段。"""

    IDENTITY_CHOICES = ((0, "超级管理员"), (1, "系统管理员"), (2, "前端用户"))

    name = models.CharField(max_length=40, verbose_name="姓名", default="")
    nickname = models.CharField(max_length=100, blank=True, default="", verbose_name="昵称")
    mobile = models.CharField(max_length=30, null=True, blank=True, db_index=True, verbose_name="手机号")
    avatar = models.CharField(max_length=255, null=True, blank=True, verbose_name="头像")
    gender = models.SmallIntegerField(choices=GENDER_CHOICES, null=True, blank=True, verbose_name="性别")
    identity = models.SmallIntegerField(choices=IDENTITY_CHOICES, default=2, verbose_name="身份标识")
    dept = models.ForeignKey(Dept, null=True, blank=True, on_delete=models.PROTECT,
                             db_constraint=False, verbose_name="所属部门")
    role = models.ManyToManyField(Role, blank=True, db_constraint=False, verbose_name="关联角色")
    # 账号级直接授权：在角色权限之上叠加，用于「同一个角色里个别账号多给/少给某个高危权限」。
    # 只做加项（不剥夺角色已有权限），避免管理上出现"到底谁给的权限"难以追溯。
    permission = models.ManyToManyField("MenuButton", blank=True, db_constraint=False,
                                        related_name="users", verbose_name="个人额外授权")
    create_datetime = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    update_datetime = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    REQUIRED_FIELDS = ["name"]

    class Meta:
        db_table = "sys_user"
        verbose_name = "用户"
        ordering = ("-id",)

    @property
    def display_name(self):
        return self.name or self.nickname or self.username

    def role_keys(self):
        return list(self.role.filter(status="1").values_list("key", flat=True))


class OperationLog(BaseModel):
    username = models.CharField(max_length=50, blank=True, default="", verbose_name="操作人")
    module = models.CharField(max_length=50, blank=True, default="", db_index=True, verbose_name="模块")
    method = models.CharField(max_length=8, verbose_name="请求方法")
    path = models.CharField(max_length=500, verbose_name="请求地址")
    body = models.TextField(blank=True, default="", verbose_name="请求参数")
    ip = models.CharField(max_length=64, blank=True, default="", verbose_name="IP")
    agent = models.CharField(max_length=200, blank=True, default="", verbose_name="UA")
    status_code = models.IntegerField(default=200, verbose_name="响应状态码")
    detail = models.TextField(blank=True, default="", verbose_name="操作详情")

    class Meta:
        db_table = "sys_operation_log"
        verbose_name = "操作日志"
        ordering = ("-id",)


class ModuleVisit(BaseModel):
    """业务模块访问计数：只统计白名单里的具体业务页，不含静态/内部接口。"""

    path = models.CharField(max_length=200, unique=True, verbose_name="模块路径")
    name = models.CharField(max_length=100, verbose_name="模块名称")
    count = models.IntegerField(default=0, verbose_name="访问次数")
    last_visit = models.DateTimeField(blank=True, null=True, verbose_name="最近访问")

    class Meta:
        db_table = "sys_module_visit"
        verbose_name = "模块访问次数"
        ordering = ("-count",)


class LoginLog(BaseModel):
    username = models.CharField(max_length=50, verbose_name="用户名")
    ip = models.CharField(max_length=64, blank=True, default="", verbose_name="IP")
    agent = models.CharField(max_length=200, blank=True, default="", verbose_name="UA")
    success = models.BooleanField(default=True, verbose_name="是否成功")
    message = models.CharField(max_length=200, blank=True, default="", verbose_name="说明")

    class Meta:
        db_table = "sys_login_log"
        verbose_name = "登录日志"
        ordering = ("-id",)


class AuditLogMixin(AuditModel):
    """给需要审计字段但不想重复定义的表用（预留）。"""

    class Meta:
        abstract = True
