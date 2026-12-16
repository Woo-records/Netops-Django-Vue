# 架构说明与改造对照

本文说明新项目相对 `django-vue-lyadmin`（下称"原项目"）的结构变化、每处优化的原因，以及刻意没有搬运的部分。

---

## 一、原项目结构

```
backend/
├── application/        settings.py（500+ 行）+ urls.py（200+ 行手写 include）
├── config.py           与 settings 循环依赖，含明文库密码/支付密钥
├── mysystem/           RBAC 模型、登录、菜单、用户
├── utils/              响应、权限、过滤、分页、viewset、32 个杂项工具
├── apps/               23 个业务 app + mall + oauth + 微信/支付宝 + 短信
└── extra_apps/         支付宝 SDK
frontend/src/
├── router/index.js     300+ 行静态路由
├── api/request.js      同一段 axios 逻辑复制 4~5 份
├── components/lycrud.vue 通用表格（685 行，但几乎没被复用）
└── views/              30k 行，每个业务页 400~600 行手写 CRUD
```

技术栈：Django 4.1 · DRF · SimpleJWT · Celery · drf-yasg · django-simple-captcha · Vue CLI(webpack)。

**能用的地方**：约定统一（统一响应、统一 ViewSet 基类、审计字段自动填充、菜单驱动权限），
这套约定本身是合理的，重构时全部保留。

**结构性问题**：

| # | 问题 | 证据 |
|---|---|---|
| 1 | 业务与框架强耦合 | 23 个 app 硬编码进 `INSTALLED_APPS`、`urls.py`、`utils/filters.py` |
| 2 | 内核反向依赖业务 | `utils/filters.py` import `apps.mall.models.OrderInfo`、`apps.platformsettings.models` |
| 3 | 重复代码 | 17 份 `import_data`/`export_data`；5 份 ping 循环任务；4 份 axios 逻辑 |
| 4 | 能力闲置 | 后端有 `web_router`，前端仍写死 300 行静态路由，只拿菜单做"能否访问"过滤 |
| 5 | 权限性能 | 每请求 `role.values('permission__api', ...)` 全表拉取 + 逐条 `re.match` |
| 6 | 主键设计 | `CharField(uuid)` 主键，每个二级索引多带 32 字节 |
| 7 | 日志膨胀 | 操作日志存完整请求体 + 完整响应体，同步写库 |
| 8 | 登录逻辑重叠 | 手工 `check_password` 后又 `super().validate()`，错误分支返回裸 dict 绕过统一响应 |
| 9 | 依赖陈旧 | drf-yasg 已停更且不支持 OpenAPI 3；django-simple-captcha 为一枚验证码建表 + 定时清理 |
| 10 | 构建方式 | Vue CLI + babel-polyfill + moment，构建 60s+，产物体积大 |

---

## 二、新结构

```
backend/
├── config/                     settings（纯环境变量）、urls、celery、wsgi、gunicorn
├── core/                       内核（不含任何业务）
│   ├── models.py               BaseModel / AuditModel
│   ├── response.py             ApiResponse / ok / fail
│   ├── exceptions.py           全局异常收敛
│   ├── pagination.py           page/limit/total 信封
│   ├── permissions.py          RBAC（缓存 + 预编译正则）
│   ├── filters.py              DataScopeFilter（只认 dept_belong_id）
│   ├── serializers.py          审计字段自动填充 + choices 自动 display
│   ├── viewsets.py             ResourceViewSet：CRUD/批量删/批量改/导入/导出/options
│   ├── mixins.py               BatchPingMixin / ArpSearchMixin
│   ├── excel.py                通用 Excel 导入导出
│   ├── registry.py             插件注册表
│   ├── captcha.py              SVG 验证码（无表、无依赖）
│   ├── middleware.py           操作日志（异步、截断、脱敏）
│   ├── netops.py               ping / tcp / arp 适配层
│   └── ldap_sync.py            AD 同步 / 建号 / 改密适配层
├── system/                     用户、角色、菜单、部门、字典、日志
├── plugins/<key>/{models.py, api.py}    业务模块，自动发现
└── tests/                      接口冒烟测试（12 项）
frontend/src/
├── api/request.js              单例 axios + 拦截器 + token 自动刷新
├── api/index.js                crud(resource) 工厂
├── router/index.js             3 条静态路由 + 菜单动态挂载
├── components/ProTable/        配置式表格组件
├── config/resources.js         17 个模块的 schema
└── views/plugins/dynamic.vue   所有业务页共用一个组件
```

---

## 三、逐项优化对照

### 1. 业务插件化

| | 原项目 | 新项目 |
|---|---|---|
| 新增模块 | 建 9 个文件 → 改 `settings.INSTALLED_APPS` → 改 `urls.py` 加 include → 后台建菜单 → 后台配按钮权限 | 建 `models.py` + `api.py` → 跑 `init_data` |
| 删除模块 | 同上反向操作，漏一处就报错 | 删目录（或用 `PLUGIN_DISABLED` 环境变量禁用） |
| 代码量/模块 | 约 600 行（models/serializers/views/urls/filters/task/tests…） | 约 60~90 行 |

机制：`settings.py` 扫描 `plugins/` 下带 `models.py` 的目录自动注册 app；
`plugins/urls.py` 导入各模块 `api.py`，从 `REGISTRY` 生成路由；菜单由 `init_data` 读注册表生成。
**没有任何一处需要手工登记。**

### 2. 内核与业务解耦

原 `DataLevelPermissionsFilter` 直接 import 了三个业务模型。现在只判断
`hasattr(model, "dept_belong_id")`，内核可整包复制到任何项目。
同时把递归查部门的 N 次 SQL 改为一次取全量父子关系后在内存里遍历。

### 3. 导入导出归一

原实现（17 份，每份约 40 行）的问题：用 pandas 读入后 `to_excel` 写回**同一个已上传文件**，
再 openpyxl 读一遍——同一份文件读写两次，且依赖 pandas（几十 MB）。
现在 `core/excel.py` 两个函数搞定：表头取模型 `verbose_name`，导入按表头映射字段、
逐行走序列化器校验、`transaction.atomic` 整批回滚。

### 4. 批量探测归一

`device_check / device_monitor / internet_line / port_search / network_device` 原本各有一份
"for 循环 + subprocess ping + celery 任务"。现在 `BatchPingMixin` 声明字段即可：
`ping_field / status_field / delay_field / online_time_field`，内部用线程池并发（默认 32 并发），
几十台设备从串行 30s+ 降到 1~2s。

### 5. 权限校验

```
原：每请求 → 查 role 表 → 查 permission 表 join → N 次 re.match
新：每请求 → 读缓存（key 带版本号）→ 命中则 0 查询，正则已编译
```
角色/菜单/按钮变更时 `bump_permission_version()` 自增版本号，缓存自然失效，无需遍历清理。

### 6. 主键与索引

`CharField(uuid)` → `BigAutoField`。SQLite/MySQL 下主键与二级索引体积显著下降，
分页 `ORDER BY id` 也走顺序扫描而不是随机字符串比较。
需要对外暴露不可枚举 ID 的模块，可以额外加 `uid` 字段，不把两者混为一谈。

### 7. 操作日志

| | 原项目 | 新项目 |
|---|---|---|
| 记录范围 | 全部请求 | 仅写操作（GET 不记） |
| 内容 | 完整请求体 + 完整响应体 | 请求体截断 2000 字符，密码类字段打码，响应只存状态码 |
| 写库 | 请求链路内同步 | 线程池异步，接口不等待 |

### 8. 统一响应

原项目登录失败返回裸 `{"code":4000,...}`，其他地方可能是 DRF 原生错误结构。
现在 `custom_exception_handler` 把所有异常（含 `ValidationError`、`IntegrityError`、`Http404`）
都收敛为 `{code, msg, data}`，前端只有一条判断路径。

### 9. 验证码

`django-simple-captcha` 为验证码建一张表，还要定时清理过期行。
改为服务端生成 SVG（`core/captcha.py`），码值存缓存、5 分钟过期、一次性使用，
**零依赖、零表、零清理任务**，前端 `<img :src="dataUrl">` 直接显示。

### 10. 前端请求层

原 `request.js`：`PUT/DELETE`、`GET2`、`else` 三个分支各写一遍 40 行的 Promise 包装，
`Authorization: 'JWT ' + token` 硬编码，无 401 处理（靠业务码 4001 弹窗）。
现在：单实例 + 请求拦截器注入 token + 响应拦截器统一拆信封，
遇到 4001 自动用 refresh token 续期并重放原请求，失败才跳登录。
后端 `AUTH_HEADER_TYPES = ("Bearer", "JWT")` 同时兼容旧前端的 `JWT` 前缀。

### 11. 动态路由

原项目后端 `web_router` 只被用来判断"菜单名是否在白名单"，前端仍是 300 行静态路由，
新增页面必须改前端。
现在登录后拉 `/api/system/menu/routes/`，用 `router.addRoute('Root', route)` 挂载，
组件路径由后端菜单的 `component` 字段映射（`import.meta.glob`）。**加模块不用改前端路由。**

### 12. 配置式 CRUD

原项目 `views/apps/A3-XiTongLianJie/systemLink.vue` 472 行 + `addLink.vue` 148 行。
现在对应 `config/resources.js` 里 14 行 schema：

```js
system_link: {
  title: '系统链接',
  columns: [{ prop: 'area', label: '区域' }, /* ... */],
  formFields: [{ prop: 'link', label: '链接地址' }, /* ... */],
  actions: [{ label: '刷新状态', action: 'refresh_status', method: 'put' }]
}
```
搜索栏、分页、新增/编辑弹窗、批量删除、导入导出、批量动作全部由 `ProTable` 提供。

### 13. 依赖减法

| 移除 | 原因 | 替代 |
|---|---|---|
| drf-yasg | 停更，OpenAPI 2 | drf-spectacular（OpenAPI 3） |
| django-simple-captcha | 为一枚验证码建表 + 定时清理 | 内置 SVG 验证码 |
| pandas | 只为读 Excel，包体几十 MB | openpyxl |
| babel-polyfill / core-js | 目标浏览器已支持 ES2015+ | 无 |
| channels | 原项目里是注释状态 | 无（需要时再加） |
| `extra_apps/python_alipay_sdk` | 未使用 | 无 |

---

## 四、权限模型

```
User ──M2M── Role ──M2M── Menu ──1:N── MenuButton(api 正则 + method)
                └──M2M── Dept（data_range=4 时生效）
```

- **接口级**：`RBACPermission` 比对 `MenuButton.api`（支持 `{id}` 占位，实际编译为 `[^/]+`）与请求方法。
- **数据级**：`DataScopeFilter` 按角色 `data_range` 取并集：
  `0 仅本人 / 1 本部门 / 2 本部门及以下 / 3 全部 / 4 自定义部门`。
- **前端按钮级**：`v-hasPerm="'network_device:add'"`，权限值由 `/menu/routes/` 下发。
- **授权维度**：按「分组 → 菜单 → 接口按钮」勾选；数据范围统一「全部数据」，
  部门只作为用户组织信息，不参与授权（`data_range` 字段保留以兼容旧数据）。

新增模块时 `init_data` 会自动为每个资源生成 6 条标准按钮权限：

```
{key}:list   GET  ^{prefix}$
{key}:add    POST ^{prefix}$
{key}:edit   PUT  ^{prefix}[^/]+/$
{key}:del    DELETE ^{prefix}[^/]+/$
{key}:export GET  ^{prefix}export_excel/$
{key}:import POST ^{prefix}import_excel/$
```

---

## 五、数据模型对照

| 原表 | 新表 | 说明 |
|---|---|---|
| `lyadmin_users` | `sys_user` | 去掉 `Post` 关系、`balance`、`vipid`；保留 dept/role/identity |
| `lyadmin_role` | `sys_role` | 保留 `data_range` 与三种 M2M |
| `lyadmin_menu` / `lyadmin_menu_button` | `sys_menu` / `sys_menu_button` | 去掉 `isautopm`、`cache` 保留为布尔 |
| `lyadmin_dept` | `sys_dept` | 同构 |
| `lyadmin_dictionary(_detail)` | `sys_dictionary(_item)` | 同构，改名更直白 |
| `lyadmin_operation_log` / `login_log` | `sys_operation_log` / `sys_login_log` | 字段精简 |
| `app_network_device` 等 17 张 | `net_*` / `ad_*` | 字段语义与原表一致，方便做数据迁移 |

> 迁移旧数据时，按字段名逐列映射即可；主键从 uuid 变为自增，
> 如有外键引用需要先建映射表（`old_uuid → new_id`）。

---

## 六、刻意没有搬运的部分

| 模块 | 原因 |
|---|---|
| `mall`（商品/订单/优惠券/购物车，357 行模型 + 2225 行代码） | 与网络运维业务无关，属于框架自带的演示商城 |
| `oauth`（微信小程序/公众号/字节小程序登录） | 依赖外部 appid/密钥，后台管理场景用不到；需要时按插件范式加回 |
| 微信支付 / 支付宝 / 短信（阿里云、腾讯云、云片、极光） | 同上，密钥类集成不放进通用底座 |
| `lycrontab`（864 行可视化定时任务） | 实现较重且与业务耦合；新项目保留 Celery 基础设施，需要时再补一个 beat 管理页 |
| `lywebsocket`（Web Terminal） | 依赖 channels；终端类功能建议独立服务，避免拖累主进程 |
| `post`（岗位表） | 只在用户表单挂了一个空关系，无业务使用 |
| `i18n` | 原项目引入了 vue-i18n 但只留一句注释"此功能只是示例" |

需要其中任何一项，都可以按"新增模块"的方式加回，不影响现有代码。

---

## 七、已知取舍

1. **SQLite 默认**：为了"拿到就能跑"。生产切 MySQL 只需改 `.env` 的 `DB_ENGINE/DB_*`，
   注意 MySQL 下 `CONN_MAX_AGE` 建议 60，避免 8 小时空闲断连。
2. **本地内存缓存**：`REDIS_URL` 为空时用 LocMemCache，单进程可用；
   gunicorn 多 worker 或需要单点登录时必须配 Redis，否则权限缓存与 token 各 worker 不一致。
3. **SNMP 指标**：巡检/监控的 CPU、内存、温度目前是手工维护字段，只自动采集时延与可达性。
   接 SNMP 只需在 `plugins/*/tasks.py` 里补采集函数，写回同一批字段，前端不用改。
4. **配置备份**走 SSH（netmiko）抓 `running-config`，未配置账号时接口返回明确原因而不是 500。
5. **测试覆盖**目前集中在认证、权限、CRUD、导入导出、错误结构，业务采集逻辑依赖外部设备未覆盖。
