# NetOps 管理平台

基于 Django + Vue 重构的企业网络运维（NetDevOps）中后台，集成了设备资产管理、巡检/性能监控、配置备份、端口搜索、AD 账号管理、无线接入审计、网络统一视图等功能。后端采用「内核瘦身 + 业务插件化」，前端采用「配置化表格 + 动态路由」。

- 后端：Django 5.1 · DRF · SimpleJWT · Celery · MySQL / SQLite · Redis
- 前端：Vite 6 · Vue 3.5 · Element Plus · Pinia · Vue Router
- 配套服务：`services/netview`（网络设备统一视图）、`services/wlanaudit`（无线接入审计）

## 功能模块

- **设备资产 / 巡检 / 监控**：统一设备台账，ICMP 巡检、SNMP 性能采集、阈值告警与离线通知。
- **配置备份**：SSH 只读抓取网络设备配置，支持定时/批量/单台备份、`免备份`标签、失败清单一览与按天记录筛选。
- **AD 账号管理**：域账号同步、检索、重置密码/解锁、密码到期邮件提醒。
- **端口搜索 / 无线审计 / 统一视图**：接入交换机端口反查、无线非法接入审计与处置、在线会话聚合视图。
- **系统管理**：用户、角色、菜单按钮级 RBAC、接口级权限、操作日志。

## 目录结构

```
.
├── backend/                  # Django 后端（config/core/system/plugins/tests）
├── frontend/                 # Vue 3 前端源码
├── services/
│   ├── netview/              # 网络统一视图服务（FastAPI）
│   └── wlanaudit/            # 无线审计服务
├── deploy/
│   ├── nginx/                # 网关配置
│   └── mysql-init/           # 数据库初始化脚本
├── docs/ARCHITECTURE.md      # 架构说明
├── docker-compose.yml        # 一键部署编排
├── .env.example              # 环境变量示例
└── Makefile
```

## 快速开始（本地开发）

### 1. 后端

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt

cp ../.env.example .env
# 本地用 SQLite 时把 .env 中 DB_ENGINE 改为 sqlite，并留空 REDIS_URL 即可
python manage.py migrate
python manage.py init_data        # 初始化部门/角色/菜单/接口权限与管理员
python manage.py runserver 0.0.0.0:8000
```

> `init_data` 首次执行会创建 `admin` 账号：如设置了 `INIT_ADMIN_PASSWORD` 则使用该口令，否则自动生成 16 位随机强口令并在命令输出中打印一次。请登录后及时修改。

### 2. 前端

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173
```

接口文档（DEBUG=True 时）：`http://localhost:8000/api/docs/`

## Docker Compose 部署

```bash
# 1) 准备环境变量：务必修改其中所有密码与密钥
cp .env.example .env

# 2) 构建前端静态产物
cd frontend && npm install && npm run build && cd ..

# 3) 启动
docker compose up -d --build
```

- 访问入口：`http://<服务器地址>/`
- MySQL / Redis 仅绑定本地回环，不直接对外暴露；对外只开放前端 80 端口。
- 首次启动会自动执行数据库迁移与 `init_data`。
- 可选配置文件（不提交到版本库）：
  - `backend/config/backup-target-profiles.json`：非默认厂商设备的 SSH 备份账号配置，格式见 `backend/config/backup-target-profiles.example.json`（权限建议 `root:root 0600`）。
- `services/netview`、`services/wlanaudit` 的采集目标、队列与 SMTP 等均通过 `.env` 注入，按实际环境填写。

## 环境变量说明

见 [`.env.example`](.env.example)。生产环境务必至少修改：

- `SECRET_KEY`、`DB_PASSWORD`、`DB_ROOT_PASSWORD`、`REDIS_PASSWORD`
- `ALLOWED_HOSTS`、`CORS_ALLOW_ALL=False`
- `NETMIKO_USERNAME/NETMIKO_PASSWORD`、`LDAP_*`、`ATRUST_*`、`WLAN_*` 等外部系统凭据

## 开发约定

- 新增业务模块：在 `backend/plugins/<key>/` 下放置 `models.py` 与 `api.py`，使用 `@register(...)` 注册即可自动生成路由、菜单与权限按钮；无需修改全局 URL 或 settings。
- 前端通用页面由 `frontend/src/config/resources.js` 的 schema 驱动，新增模块只需补充配置。
- 后端通用能力统一在 `core/`（响应、异常、分页、权限、数据范围、ViewSet、Excel 导入导出等）。

## 文档

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)：架构说明与改造对照
- [`docs/GITHUB_GUIDE.md`](docs/GITHUB_GUIDE.md)：GitHub 仓库配置、Actions CI/CD、服务器环境变量与部署指南

## 安全说明

- 仓库内不包含任何真实凭据、密钥、数据库或运行数据；`.env`、`.secret_key`、`db.sqlite3`、日志、媒体文件、构建产物与备份均已忽略。
- 生产部署请关闭 `DEBUG`、限制 `ALLOWED_HOSTS`、使用随机强口令，并按需通过反向代理启用 HTTPS。
- 部分功能涉及网络设备 SSH、AD/LDAP、无线控制器操作，请使用最小权限只读账号，并遵循所在组织的安全规范。
