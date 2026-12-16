# 网络用户统一视图

整合多个网络接入系统的用户数据，提供统一视图看实时在线用户、跨系统关联、历史趋势。

> 当前支持系统：**深信服 AC**（×5）、**Aruba MM**（×1）、**深信服 aTrust**（×1）

---

## ⚠️ 重要：本文档为早期设计稿，实际部署方式已变更

> **本文档通篇的「Docker Compose + PostgreSQL + :8080」是早期设计稿，与实际生产部署不一致，切勿照做。** 实际部署如下：

| 项目 | 设计稿（本文档正文） | **实际生产（以此为准）** |
|------|------------------|----------------------|
| 部署方式 | Docker Compose | **systemd + uvicorn**（`net-user-dashboard.service`，`User=root`） |
| 数据库 | PostgreSQL 15 | **MySQL**（连接信息由环境变量配置） |
| 监听端口 | `:8080` | **`:8900`**（`--host 0.0.0.0 --port 8900`） |
| 启动命令 | `docker compose up` | `/opt/net-user-dashboard/.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8900` |

**部署步骤（简版）**：拉取代码 → 建 `.venv` 并安装 `requirements.txt` → 配置 `.env`（DB/AD/SECRET_KEY）→ 使用 `deploy/net-user-dashboard.service` 注册 systemd 服务 → 访问 `http://<服务器地址>:8900`。

> 完整的部署指南、逻辑图、配置要点、运维手册见 ima 知识库《网络用户看板》中的三份文档（部署指南 / 源代码 / 运维手册）。

---

## 一、整体架构

```
┌──────────────────────────────────────────────────────────┐
│                   Linux 服务器                            │
│  ┌────────────────────────────────────────────────────┐  │
│  │  Docker Compose                                    │  │
│  │  ┌──────────────────┐    ┌──────────────────────┐  │  │
│  │  │  nud-app          │    │  nud-db (PostgreSQL)│  │  │
│  │  │  FastAPI :8000    │◄──►│  :5432              │  │  │
│  │  │  - REST API       │    │  - systems          │  │  │
│  │  │  - 静态前端       │    │  - raw_sessions     │  │  │
│  │  │  - APScheduler    │    │  - unified_users    │  │  │
│  │  │    每5min采集     │    │  - collection_logs  │  │  │
│  │  └─────────┬──────────┘    └────────────────────┘  │  │
│  └────────────┼────────────────────────────────────────┘  │
└───────────────┼───────────────────────────────────────────┘
                │ HTTPS REST API
   ┌────────────┼──────────────────────────┐
   ▼            ▼                          ▼
┌──────┐  ┌──────────┐               ┌──────────┐
│ 5×AC │  │ Aruba MM │               │ aTrust   │
│      │  │          │               │          │
└──────┘  └──────────┘               └──────────┘
```

- **后端**：FastAPI + SQLAlchemy + APScheduler，每 `COLLECT_INTERVAL_SECONDS` 秒（默认 300=5分钟）轮询各系统 API
- **数据库**：PostgreSQL 15
- **前端**：Vue 3 + Element Plus + ECharts，单页应用，FastAPI 直接提供静态文件
- **鉴权**：JWT 登录，默认账号 `admin / admin@123`（首次启动自动创建，强烈建议立即改密码）

---

## 二、快速启动（看效果）

> 当前默认 `USE_REAL_COLLECTORS=false`，所有系统使用 **Mock 数据**，启动后立刻就能看到完整效果。无需任何真实凭据。

### 前置要求
- Linux 服务器
- 已安装 Docker 与 Docker Compose（v2+）

### 步骤

```bash
# 1. 拷贝整个 net-user-dashboard 目录到 Linux 服务器
scp -r net-user-dashboard user@your-server:/opt/

# 2. 进入项目目录
ssh user@your-server
cd /opt/net-user-dashboard

# 3. 复制环境变量模板并修改（生产环境务必改 SECRET_KEY 和 ADMIN_PASSWORD）
cp backend/.env.example backend/.env
vi backend/.env

# 4. 一键启动
docker compose up -d --build

# 5. 查看启动日志
docker compose logs -f app
```

启动成功后浏览器访问：

```
http://your-server-ip:8080
```

默认账号 `admin / admin@123`，登录即可看到：
- 总览页：4 个统计卡片 + 24h 在线趋势图 + 7 个系统的状态卡片
- 系统视图：选中任一系统查看在线用户列表 + 采集日志
- 用户视图：跨系统统一用户列表（按 user_name / mac / ip 关联），可搜索、查看详情
- 系统配置：管理 7 个系统的接入配置 + 立即采集按钮

首次启动后约 5 秒内会触发首次采集（看启动日志 `=== collection run start ===`），刷新页面即可看到数据。

---

## 三、接入真实系统

整套框架已就绪，接入真实系统只需要 **3 步**：

### 步骤 1：修改 `.env` 切换到真实采集模式

```bash
vi backend/.env
# 修改这一行为
USE_REAL_COLLECTORS=true
```

重启服务：

```bash
docker compose restart app
```

### 步骤 2：在前端"系统配置"页填入各系统 API 信息

登录后进入「系统配置」Tab，点编辑，依次填入每个系统的：
- **API 地址**（含协议和端口，如 `https://ac.example.com:8443`）
- **API 账号**
- **API 密码**（首次填写后会保存，编辑时留空表示不修改）

### 步骤 3：点"立即采集一次"测试

如果接口路径或字段映射有问题，会在采集日志里看到错误信息。根据错误调整即可。

---

## 四、各系统 API 接入要点

> ⚠️ **关键提醒**：以下接口路径基于公开文档常见模式，**不同版本可能有差异**。建议先用 curl/Postman 验证接口可达，再切换到真实模式。

### 4.1 深信服 AC（5 台）

**采集器代码**：`backend/collectors/ac.py`

| 项目 | 说明 |
|------|------|
| 系统类型 | `ac` |
| 需开启功能 | AC 管理后台 → 系统配置 → 系统选项 → RESTful API（**默认关闭，需手动开**） |
| 登录接口 | `POST /api/v1.0/rest/auth/login`，body `{"username":"...","password":"..."}`，返回 token |
| 在线用户接口 | `GET /api/v1.0/rest/online_user/list?page=1&size=1000`，Header `Authorization: Bearer {token}` |
| 关键字段 | `user_name` / `ip` / `mac` / `login_time` / `duration` / `in_bytes` / `out_bytes` |
| HTTPS 证书 | AC 默认自签证书，`extra.https_verify` 默认 False 已绕过 |

**真实接口路径与字段映射可能需要调整**，请抓一份真实响应贴到 `raw` 字段（已自动保留），然后修改 `ac.py` 第 50-65 行的字段映射。

### 4.2 Aruba MM（1 套）

**采集器代码**：`backend/collectors/aruba_mm.py`

| 项目 | 说明 |
|------|------|
| 系统类型 | `aruba_mm` |
| API 端口 | 默认 4343，需在 MM 上启用 REST API |
| 登录接口 | `POST /rest/login`，body `{"user":"...","passwd":"..."}`，返回 `session_id` |
| 在线用户接口 | `GET /v1/configuration/showcommand?command=show+user+table`，Header `session_id: {token}` |
| 关键字段 | `Name` / `IP` / `MAC` / `Role` / `Age`（秒，自动换算为登录时间） / `Input Bytes` / `Output Bytes` |
| 替代方案 | 如果用 Aruba Central 云端，需改用 OAuth + `/central/v2/...` 接口，需另外开发 |

### 4.3 深信服 aTrust（1 套）

**采集器代码**：`backend/collectors/atrust.py`

| 项目 | 说明 |
|------|------|
| 系统类型 | `atrust` |
| 登录接口 | `POST /api/v1/admin/login`，body `{"username":"...","password":"..."}`，返回 token |
| 在线用户接口 | `GET /api/v1/online_user?page=1&size=1000`，Header `Authorization: Bearer {token}` |
| 关键字段 | `username` / `ip` / `mac` / `device` / `login_time` / `duration` / `in_bytes` / `out_bytes` |

---

## 五、数据关联策略

跨系统同一人的识别策略（优先级从高到低）：

1. **用户名相同** → 视为同一人（最可靠）
2. **MAC 相同** → 视为同一人（同一台设备）
3. **IP 相同** → 视为同一人（弱关联，仅在 DHCP 静态绑定场景可信）

任一字段匹配即合并到同一 `unified_users` 记录。前端「用户视图」会展示每个用户当前在哪些系统有在线会话。

> 注：若不同人共用同一 IP（如 NAT 后），可能误关联。建议优先依赖 `user_name`。

---

## 六、API 速览

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/auth/login` | 登录，返回 JWT |
| GET | `/api/auth/me` | 当前用户 |
| GET | `/api/overview` | 总览数据 |
| GET | `/api/overview/trend?hours=24` | 趋势数据 |
| GET | `/api/systems` | 系统列表 |
| POST | `/api/systems` | 新建系统 |
| PUT | `/api/systems/{id}` | 修改系统 |
| DELETE | `/api/systems/{id}` | 删除系统 |
| GET | `/api/systems/{id}/users` | 系统在线用户 |
| GET | `/api/systems/{id}/logs` | 系统采集日志 |
| GET | `/api/users?q=xxx` | 统一用户列表 |
| GET | `/api/users/{id}` | 用户详情 |
| PUT | `/api/users/{id}/department` | 修改部门 |
| POST | `/api/collect/now` | 立即触发采集 |

---

## 七、运维命令

```bash
# 查看实时日志
docker compose logs -f app

# 重启应用（改了 .env 后生效）
docker compose restart app

# 完全重建
docker compose down && docker compose up -d --build

# 进入数据库容器执行 SQL
docker compose exec db psql -U nud -d nud
# 常用 SQL:
#   SELECT name, type, enabled FROM systems;
#   SELECT COUNT(*) FROM raw_sessions;
#   SELECT COUNT(*) FROM unified_users;
#   DELETE FROM raw_sessions WHERE collected_at < '2026-01-01';  -- 清理历史数据

# 修改 admin 密码（需进入 app 容器执行 Python）
docker compose exec app python -c "
from backend.database import db_session
from backend.models import User
from backend.auth import hash_password
with db_session() as db:
    u = db.query(User).filter(User.username=='admin').first()
    u.hashed_password = hash_password('your-new-password')
    db.commit()
print('done')
"
```

---

## 八、常见问题

**Q: 启动后看不到数据？**
A: 等首次采集完成（约 5-10 秒），刷新页面。或点「系统配置 → 立即采集一次」。

**Q: 切换真实模式后采集失败？**
A: 在「系统视图」选对应系统，下方「采集日志」会显示错误。常见原因：API 路径不符、字段名不同、证书问题、账号无权限。可临时改回 `USE_REAL_COLLECTORS=false` 看 mock 数据，不影响业务。

**Q: 数据会无限增长吗？**
A: 当前没有自动清理策略。建议定期执行：
```sql
DELETE FROM raw_sessions WHERE collected_at < NOW() - INTERVAL '30 days';
```
或后续在 scheduler.py 中加一个清理任务（参考已有的 collect_once 模式）。

**Q: 想加新系统类型怎么办？**
A: 在 `backend/collectors/` 下新建一个 `xxx.py`，继承 `BaseCollector` 实现 `fetch_online_users`，然后在 `registry.py` 的 `_REAL_COLLECTORS` 字典中注册 `{type: CollectorClass}` 即可。前端「系统配置」新建系统时选 type 即可。

---

## 九、目录结构

```
net-user-dashboard/
├── docker-compose.yml         # 一键部署
├── .gitignore
├── README.md
├── backend/
│   ├── Dockerfile
│   ├── .env.example
│   ├── requirements.txt
│   ├── __init__.py
│   ├── main.py                # FastAPI 入口
│   ├── config.py              # 配置（从环境变量读取）
│   ├── database.py            # 数据库连接
│   ├── models.py              # ORM 模型
│   ├── auth.py                # JWT 鉴权
│   ├── scheduler.py           # 定时采集调度器
│   ├── reconciler.py          # 跨系统用户关联
│   ├── collectors/
│   │   ├── base.py            # 采集器基类
│   │   ├── mock_data.py       # Mock 采集器
│   │   ├── ac.py              # 深信服 AC 采集器
│   │   ├── aruba_mm.py        # Aruba MM 采集器
│   │   ├── atrust.py          # 深信服 aTrust 采集器
│   │   └── registry.py        # 采集器工厂
│   └── routers/
│       ├── auth.py            # 登录/当前用户
│       ├── overview.py        # 总览
│       ├── systems.py         # 系统配置/数据
│       └── users.py           # 统一用户
└── frontend/
    ├── index.html
    └── assets/
        ├── style.css
        └── app.js             # Vue 3 SPA 主代码
```
