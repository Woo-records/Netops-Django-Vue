"""一键初始化：部门 / 角色 / 超管 / 菜单 / 接口权限。

菜单与权限的组织原则：
- 菜单分 4 个业务分组，另有两个「一级直达」页面（全网接入总览、无线审计），
  点击即可进入，不再多一层子菜单；都可在「用户权限管理 → 菜单管理」里调整；
- 同类小页面可用 SUBGROUPS 收成二级分组（如「设备监控 → SNMP配置」）；
- 授权以「菜单（子菜单）→ 按钮/接口」为维度，不再按部门划分数据归属；
  所有角色的数据范围统一为「全部数据」，部门只作为组织信息展示。

    python manage.py init_data
"""
import os
import secrets
import string

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from core.permissions import bump_permission_version
from core.registry import grouped_resources
from system.models import Dept, Menu, MenuButton, Role, User

# P0-2：管理员初始口令不再硬编码在源码里。
#   - 若设置了 INIT_ADMIN_PASSWORD 环境变量，则用它；
#   - 否则随机生成 16 位强口令（仅在首次建号时使用并打印一次）。
# 已存在 admin 账号时本命令不会重置口令（get_or_create + if created）。
_INIT_ADMIN_PASSWORD = os.getenv("INIT_ADMIN_PASSWORD") or "".join(
    secrets.choice(string.ascii_letters + string.digits + "!@#$%^&*")
    for _ in range(16)
)

# 一级分组：名称 / 排序 / 图标
GROUPS = {
    "资产管理": (10, "Box"),
    "设备监控": (20, "TrendCharts"),
    "账号管理": (50, "Key"),
    "系统设置": (60, "Setting"),
}

# 二级分组：同类页面收进一个可折叠的子菜单，避免一级分组下越堆越长。
# SNMP 两页放到带图标的「SNMP配置」子菜单下，层级清楚，不再是两个散落的顶级入口
SUBGROUPS = {
    "SNMP配置": ("设备监控", "Operation", 7),
}
# 哪些插件页归到上面的二级分组
PLUGIN_SUBGROUPS = {
    "snmp_oid": "SNMP配置",
    "snmp_threshold": "SNMP配置",
}

# 系统内置页面：按分组挂载
# 用户权限 / 操作日志 / 部门 统一归入「系统设置」；字典管理已废弃，不再生成菜单
SYSTEM_PAGES = [
    {"group": "系统设置", "name": "用户管理", "path": "/system/user",
     "component": "system/user/index.vue", "component_name": "SystemUser", "icon": "User", "sort": 1,
     "buttons": [
         ("查询用户", "system:user:list", r"^/api/system/user/", 0),
         ("新增用户", "system:user:add", r"^/api/system/user/$", 1),
         ("编辑用户", "system:user:edit", r"^/api/system/user/[^/]+/$", 2),
         ("删除用户", "system:user:del", r"^/api/system/user/[^/]+/$", 3),
         ("重置密码", "system:user:reset", r"^/api/system/user/[^/]+/reset_password/$", 2),
         ("账号授权", "system:user:perm", r"^/api/system/user/[^/]+/set_permissions/$", 2),
     ]},
    {"group": "系统设置", "name": "角色权限", "path": "/system/role",
     "component": "system/role/index.vue", "component_name": "SystemRole", "icon": "Avatar", "sort": 2,
     "buttons": [
         ("查询角色", "system:role:list", r"^/api/system/role/", 0),
         ("新增角色", "system:role:add", r"^/api/system/role/$", 1),
         ("编辑角色", "system:role:edit", r"^/api/system/role/[^/]+/$", 2),
         ("删除角色", "system:role:del", r"^/api/system/role/[^/]+/$", 3),
     ]},
    {"group": "系统设置", "name": "菜单管理", "path": "/system/menu",
     "component": "system/menu/index.vue", "component_name": "SystemMenu", "icon": "Menu", "sort": 3,
     "buttons": [
         ("查询菜单", "system:menu:list", r"^/api/system/menu/", 0),
         ("新增菜单", "system:menu:add", r"^/api/system/menu/$", 1),
         ("编辑菜单", "system:menu:edit", r"^/api/system/menu/[^/]+/$", 2),
         ("删除菜单", "system:menu:del", r"^/api/system/menu/[^/]+/$", 3),
         ("菜单排序", "system:menu:sort", r"^/api/system/menu/resort/$", 1),
     ]},
    {"group": "系统设置", "name": "部门管理", "path": "/system/dept",
     "component": "system/dept/index.vue", "component_name": "SystemDept",
     "icon": "OfficeBuilding", "sort": 4,
     "buttons": [
         ("查询部门", "system:dept:list", r"^/api/system/dept/", 0),
         ("新增部门", "system:dept:add", r"^/api/system/dept/$", 1),
         ("编辑部门", "system:dept:edit", r"^/api/system/dept/[^/]+/$", 2),
         ("删除部门", "system:dept:del", r"^/api/system/dept/[^/]+/$", 3),
     ]},
    {"group": "系统设置", "name": "操作日志", "path": "/system/operation-log",
     "component": "system/log/index.vue", "component_name": "SystemOperationLog",
     "icon": "Document", "sort": 5,
     "buttons": [("查询日志", "system:log:list", r"^/api/system/operation-log/", 0)]},
]

RESOURCE_BUTTONS = [
    ("查看列表", "list", r"^{prefix}$", 0),
    ("新增", "add", r"^{prefix}$", 1),
    ("编辑", "edit", r"^{prefix}[^/]+/$", 2),
    ("删除", "del", r"^{prefix}[^/]+/$", 3),
    ("导出", "export", r"^{prefix}export_excel/$", 0),
    ("导入", "import", r"^{prefix}import_excel/$", 1),
]

# 插件页在通用 CRUD 之外的专属动作：不单独授权的话，只有超管点得动
PLUGIN_EXTRA_BUTTONS = {
    "device_check": [
        ("批量巡检", "device_check:check", r"^/api/device_check/batch_check/$", 1),
        # 巡检频率 / SNMP 采集频率：查看与保存分开授权
        ("查看巡检设置", "device_check:schedule:view",
         r"^/api/device_check/(probe_config|collect_config)/$", 0),
        ("保存巡检设置", "device_check:schedule:save",
         r"^/api/device_check/(set_probe_config|set_collect_config)/$", 1),
        # 记录 Tab 在同一个页面里，接口权限要挂到可见页上，不能依赖已删除的隐藏菜单
        ("查看巡检记录", "device_check_log:list", r"^/api/device_check_log/$", 0),
        ("查看巡检轮次", "device_check_log:rounds", r"^/api/device_check_log/rounds/$", 0),
    ],
    "aduser_mgt": [
        # 密码到期邮件提醒：查看 / 保存 / 发信分开授权，避免「能看设置」就等于「能发信」
        ("查看邮件提醒设置", "aduser_mgt:mail:view",
         r"^/api/aduser_mgt/(mail_config|mail_preview)/$", 0),
        ("保存邮件提醒设置", "aduser_mgt:mail:save",
         r"^/api/aduser_mgt/set_mail_config/$", 1),
        ("发送测试 / 立即发送提醒", "aduser_mgt:mail:send",
         r"^/api/aduser_mgt/(mail_test|mail_send)/$", 1),
    ],
    # aTrust 目录同步：建完号/开通海外后要把组权限下发到 aTrust，单独授权
    "aduser_create": [
        ("同步 aTrust 权限", "aduser_create:sync_atrust",
         r"^/api/aduser_create/sync_atrust/$", 1),
    ],
    "haiwai": [
        ("同步 aTrust 权限", "haiwai:sync_atrust",
         r"^/api/haiwai/sync_atrust/$", 1),
    ],
    "config_backup": [
        ("批量备份 / 立即备份", "config_backup:backup",
         r"^/api/config_backup/(batch_backup|backup_one|content|set_exempt|batch_set_exempt)/$", 1),
        ("查看备份设置", "config_backup:schedule",
         r"^/api/config_backup/backup_config/$", 0),
        ("保存备份设置", "config_backup:schedule:save",
         r"^/api/config_backup/set_backup_config/$", 1),
        ("查看备份记录", "config_backup_log:list", r"^/api/config_backup_log/$", 0),
        ("查看历史备份文件", "config_backup_log:content",
         r"^/api/config_backup_log/content/$", 0),
    ],
}

# 已合并掉的旧模块：菜单保留但隐藏（老链接不 404），归入新分组避免出现空分组
HIDDEN_RESOURCES = {
    "device_info": "资产管理",
    "address_object": "资产管理",
    "network_device": "资产管理",
    "iot_device": "资产管理",
    "wulian_taizhang": "资产管理",
    "device_check_log": "设备监控",
    "device_monitor_log": "设备监控",
    "config_backup_log": "设备监控",
    # 告警配置/记录不单独占菜单：统一在「告警通知」页里展示与配置
    "alert_config": "设备监控",
    "alert_record": "设备监控",
}

# 非通用 CRUD 的页面
EXTRA_PAGES = [
    {
        "group": "设备监控",
        "name": "无线与AP监控",
        "path": "/assets-monitor",
        "component": "assets/monitor.vue",
        "component_name": "AssetMonitor",
        "icon": "Connection",
        "sort": 1,
        "buttons": [
            ("查看监控", "assets:monitor", r"^/api/assets/", 0),
            # 刷新在线状态＝对全网资产发 ICMP 探测，属于消耗型动作，单独授权
            ("刷新在线状态", "assets:monitor:ping", r"^/api/assets/batch_ping/$", 1),
        ],
    },
    {
        "group": "设备监控",
        "name": "告警通知",
        "path": "/alerts",
        "component": "alerts/index.vue",
        "component_name": "AlertsIndex",
        "icon": "Bell",
        "sort": 2,
        "buttons": [
            ("查看告警配置", "alert_config:view", r"^/api/alert_config/$", 0),
            ("保存告警配置", "alert_config:config", r"^/api/alert_config/(set_config|test)/$", 1),
            ("查看告警记录", "alert_record:view", r"^/api/alert_record/$", 0),
            ("删除告警记录", "alert_record:del", r"^/api/alert_record/[^/]+/$", 3),
            ("标记恢复", "alert_record:resolve", r"^/api/alert_record/resolve/$", 2),
            ("忽略设备", "alert_record:ignore", r"^/api/alert_record/ignore/$", 2),
            ("清空告警记录", "alert_record:clear", r"^/api/alert_record/clear/$", 1),
        ],
    },
]

# 一级直达页面：不挂分组，菜单本身就是可点击页面（少一层展开）
STANDALONE_PAGES = [
    {
        "name": "全网接入总览",
        "path": "/netview",
        "component": "netview/index.vue",
        "component_name": "Netview",
        "icon": "Monitor",
        "sort": 30,
        "buttons": [
            ("查看", "integration:netview:view", r"^/api/integration/", 0),
            ("立即采集", "integration:netview:manage", r"^/api/integration/netview/collect/$", 1),
        ],
    },
    {
        "name": "无线审计",
        "path": "/wireless-audit",
        "component": "wlanaudit/index.vue",
        "component_name": "WirelessAudit",
        "icon": "Connection",
        "sort": 40,
        "buttons": [
            ("查看", "integration:wirelessaudit:view", r"^/api/integration/", 0),
            # 高危处置动作拆成独立权限点：可按角色/账号逐个授予，最小权限原则
            ("执行无线审计", "integration:wirelessaudit:run", r"^/api/integration/wlan/run/$", 1),
            ("拉黑/解封设备", "integration:wirelessaudit:block",
             r"^/api/integration/wlan/(?:block|unblock)/$", 1),
            ("白名单维护", "integration:wirelessaudit:whitelist",
             r"^/api/integration/wlan/whitelist/(?:add|delete)/$", 1),
            ("删除审计报告", "integration:wirelessaudit:report_del",
             r"^/api/integration/wlan/report/delete/$", 1),
        ],
    },
]

LEGACY_GROUP_PATHS = (
    "/g/网络运维", "/g/integration", "/system",
    "/g/网络统一视图", "/g/无线设备审计", "/g/账号与供应商",
    "/g/用户权限管理",   # 已并入「系统设置」
)
# 废弃页面：字典管理不再使用，删除其菜单（接口仍保留，不影响已有数据）；
# 性能监控已合并进设备巡检（注册已删，HIDDEN_RESOURCES 对无注册的 key 无效，直接删菜单）
DEPRECATED_PATHS = ("/system/dict", "/plugins/device_monitor")


class Command(BaseCommand):
    help = "初始化系统数据：部门、角色、管理员、菜单与接口权限"

    @transaction.atomic
    def handle(self, *args, **options):
        dept_root = self._dept("总部", None, 1)
        dept_it = self._dept("信息技术部", dept_root, 1)
        self._dept("网络运维组", dept_it, 1)

        super_role = self._role("超级管理员", "super")
        ops_role = self._role("运维管理员", "ops")
        viewer_role = self._role("只读账号", "viewer")

        admin, admin_created = self._admin(dept_it)

        groups = self._ensure_groups()
        subgroups = self._ensure_subgroups(groups)
        self._create_system_pages(groups)
        self._create_plugin_menus(groups, subgroups)
        self._create_extra_pages(groups)
        self._create_standalone_pages()
        self._cleanup_legacy_groups()

        all_menus = list(Menu.objects.all())
        super_role.menu.set(all_menus)
        super_role.permission.set(MenuButton.objects.all())

        # 运维角色：除「系统设置」（用户/角色/菜单/部门/日志）外全部可见（含一级直达页面）
        restricted = {groups["系统设置"].id} if "系统设置" in groups else set()
        pages = [m for m in all_menus if m.component]          # 所有可访问页面（含一级直达）
        ops_pages = [m for m in pages if m.parent_id not in restricted]
        ops_groups = [g for name, g in groups.items() if name != "系统设置"]
        ops_role.menu.set(ops_pages + ops_groups + list(subgroups.values()))
        ops_role.permission.set(MenuButton.objects.filter(menu__in=ops_pages))

        # 只读：仅列表/查看类按钮
        viewer_pages = [m for m in ops_pages]
        viewer_role.menu.set(viewer_pages + ops_groups + list(subgroups.values()))
        viewer_role.permission.set(MenuButton.objects.filter(menu__in=viewer_pages).filter(
            Q(value__endswith=":list") | Q(value__endswith=":view") | Q(value__endswith=":monitor")
        ))

        bump_permission_version()
        self.stdout.write(self.style.SUCCESS(
            f"初始化完成：分组 {len(groups)} 个、菜单 {len(all_menus)} 个、"
            f"接口权限 {MenuButton.objects.count()} 条\n"
            + (
                f"新建管理员 {admin.username}，初始口令：{_INIT_ADMIN_PASSWORD}"
                "（请登录后立即修改；可用环境变量 INIT_ADMIN_PASSWORD 指定）"
                if admin_created
                else f"管理员 {admin.username} 已存在，口令未改动"
            )
        ))

    # ---------------- 内部方法 ----------------
    def _sync_buttons(self, menu, buttons):
        """按代码声明同步按钮权限：更新/新增声明项，删除已下线的旧权限点。

        删除是必要的：旧版本里的「拉黑/加白」这类粗粒度按钮若留着，
        角色授权树里会继续出现一个能一次放开所有高危接口的僵尸权限点。
        """
        values = []
        for label, value, api, method in buttons:
            values.append(value)
            MenuButton.objects.update_or_create(
                menu=menu, value=value,
                defaults={"name": label, "api": api, "method": method},
            )
        menu.buttons.exclude(value__in=values).delete()

    def _dept(self, name, parent, sort):
        dept, _ = Dept.objects.get_or_create(name=name, parent=parent, defaults={"sort": sort})
        return dept

    def _role(self, name, key):
        # 数据范围统一为「全部数据」：授权只按菜单，不按部门
        role, _ = Role.objects.get_or_create(key=key, defaults={"name": name, "data_range": 3})
        if role.data_range != 3:
            role.data_range = 3
            role.save(update_fields=["data_range"])
        return role

    def _admin(self, dept):
        user, created = User.objects.get_or_create(
            username="admin",
            defaults={"name": "超级管理员", "is_staff": True, "is_superuser": True,
                      "identity": 0, "dept": dept},
        )
        if created:
            user.set_password(_INIT_ADMIN_PASSWORD)
            user.save()
        return user, created

    def _upsert_menu(self, path, defaults):
        """按 path 落库菜单，返回 (menu, created)。

        已存在的菜单**不覆盖 sort**：管理员在「菜单管理」里上下移动过顺序后，
        再跑一次 init_data 不能把它重置回代码里的默认值。名称/父级/图标等
        结构性字段仍然以代码为准。
        """
        menu = Menu.objects.filter(path=path).first()
        if menu is None:
            return Menu.objects.create(path=path, **defaults), True
        for field, value in defaults.items():
            if field == "sort":
                continue
            setattr(menu, field, value)
        menu.save()
        return menu, False

    def _ensure_groups(self):
        groups = {}
        for name, (sort, icon) in GROUPS.items():
            menu, _ = self._upsert_menu(
                f"/g/{name}",
                {"name": name, "icon": icon, "sort": sort,
                 "component": None, "component_name": None, "visible": True},
            )
            groups[name] = menu
        return groups

    def _ensure_subgroups(self, groups):
        """二级分组：只承载子页面，自身不可点击（component 为空）。"""
        subs = {}
        for name, (parent_name, icon, sort) in SUBGROUPS.items():
            parent = groups.get(parent_name)
            if not parent:
                continue
            menu, _ = self._upsert_menu(
                f"/g/{parent_name}/{name}",
                {"name": name, "parent": parent, "icon": icon, "sort": sort,
                 "component": None, "component_name": None, "visible": True},
            )
            subs[name] = menu
        return subs

    def _create_system_pages(self, groups):
        for page in SYSTEM_PAGES:
            parent = groups.get(page["group"])
            menu, _ = self._upsert_menu(
                page["path"],
                {"name": page["name"], "parent": parent, "icon": page["icon"],
                 "sort": page["sort"], "component": page["component"],
                 "component_name": page["component_name"], "visible": True},
            )
            self._sync_buttons(menu, page.get("buttons", []))

    def _create_plugin_menus(self, groups, subgroups):
        order_base = 0
        for group_name, metas in grouped_resources().items():
            order_base += 1
            for index, meta in enumerate(metas, start=1):
                # 已合并/废弃的旧页面不再建菜单；API 路由保留给新页面和历史数据用
                if meta.key in HIDDEN_RESOURCES:
                    continue
                # 先按插件页指定的二级分组挂载，再退回 group 同名分组 / 一级分组
                subgroup = PLUGIN_SUBGROUPS.get(meta.key) or group_name
                parent = subgroups.get(subgroup) or groups.get(group_name)
                if not parent:
                    # 插件声明的分组不在标准分组里（历史遗留），退回资产管理，避免整段丢失
                    parent = groups.get("资产管理")
                if not parent:
                    continue
                menu, _ = self._upsert_menu(
                    meta.route_path,
                    {
                        "name": meta.name,
                        "parent": parent,
                        "icon": meta.icon,
                        "sort": index,
                        "component": "plugins/dynamic.vue",
                        "component_name": f"Plugin{meta.key.title().replace('_', '')}",
                        "visible": meta.key not in HIDDEN_RESOURCES,
                    },
                )
                prefix = f"^/api/{meta.key}/"
                self._sync_buttons(menu, [
                    (label, f"{meta.key}:{suffix}", pattern.format(prefix=prefix), method)
                    for label, suffix, pattern, method in RESOURCE_BUTTONS
                ] + PLUGIN_EXTRA_BUTTONS.get(meta.key, []))

    def _create_extra_pages(self, groups):
        for page in EXTRA_PAGES:
            menu, _ = self._upsert_menu(
                page["path"],
                {
                    "name": page["name"], "parent": groups.get(page["group"]),
                    "icon": page["icon"], "sort": page["sort"], "component": page["component"],
                    "component_name": page["component_name"], "visible": True,
                },
            )
            self._sync_buttons(menu, page.get("buttons", []))

    def _create_standalone_pages(self):
        """一级直达页面：parent 为空，菜单本身就是页面。"""
        for page in STANDALONE_PAGES:
            menu, _ = self._upsert_menu(
                page["path"],
                {
                    "name": page["name"], "parent": None,
                    "icon": page["icon"], "sort": page["sort"], "component": page["component"],
                    "component_name": page["component_name"], "visible": True,
                },
            )
            self._sync_buttons(menu, page.get("buttons", []))

    def _cleanup_legacy_groups(self):
        """清理改造前的旧分组、废弃页面与已下线插件（如 ad_user）的残留菜单；用户自建的不动。"""
        for path in LEGACY_GROUP_PATHS:
            menu = Menu.objects.filter(path=path, component__isnull=True).first()
            if menu and not menu.children.exists():
                menu.delete()
        # 废弃页面（字典管理）+ AD 账号总表（已并入账号管理）
        for path in DEPRECATED_PATHS:
            Menu.objects.filter(path=path).delete()
        Menu.objects.filter(path="/plugins/ad_user").delete()
        # 已合并进新页面的旧台账：菜单彻底删掉（接口仍保留给历史数据与跨页引用）
        Menu.objects.filter(path__in=[f"/plugins/{key}" for key in HIDDEN_RESOURCES]).delete()
