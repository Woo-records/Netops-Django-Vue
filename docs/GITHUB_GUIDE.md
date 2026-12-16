# GitHub 配置与部署指南

本指南说明如何把本仓库发布到 GitHub、配置协作保护与 CI/CD，以及如何在生产服务器上配置和部署。文中所有地址、账号、路径、密钥均为占位示例，请替换为你的实际值。

## 1. 推送前检查

干净目录已执行过 `git init -b main` 并完成首次提交。推送前先确认：

```bash
cd netops-admin-github
git status --short          # 应为空
git log --oneline -3       # 确认只有清理后的提交
```

确认没有把敏感文件带进版本库：

```bash
# 不应输出任何内容（.env.example 除外）
git ls-files | grep -E '(^|/)\.env($|\.)|secret_key|db\.sqlite3|\.log$|\.tgz$|node_modules|/dist/'
```

如果之前误提交过真实密码 / API Key：**先在各平台轮换（重置）该凭据**，再清理 Git 历史（例如 `git filter-repo`），不要只在新提交里删掉——旧提交仍可被读取。

## 2. 创建 GitHub 仓库并推送

### 方式 A：网页创建

1. 打开 GitHub → 右上角 **+** → **New repository**。
2. 填写仓库名（如 `netops-admin`），选择 **Private**（推荐，内部运维平台）或 Public。
3. **不要**勾选 “Add a README / .gitignore / license”（本地已有）。
4. 点击 **Create repository**，复制仓库地址。

```bash
cd netops-admin-github
git remote add origin git@github.com:<OWNER>/<REPO>.git
git push -u origin main
```

### 方式 B：GitHub CLI

```bash
gh auth login
cd netops-admin-github
gh repo create <REPO> --private --source=. --remote=origin --push
```

### 连接方式与凭据

- **SSH（推荐）**：
  ```bash
  ssh-keygen -t ed25519 -C "your-email@example.com"
  cat ~/.ssh/id_ed25519.pub    # 复制到 GitHub → Settings → SSH and GPG keys
  ssh -T git@github.com        # 看到 success 即通
  ```
- **HTTPS + PAT**：GitHub → Settings → Developer settings → Personal access tokens，创建至少含 `repo` 权限的 token；推送时用户名填 GitHub 账号、密码填 token。不要把 token 写入 `.git/config` 或脚本提交到仓库。

## 3. 仓库基础设置

进入仓库 **Settings** 建议完成以下配置：

| 位置 | 配置项 | 建议 |
|---|---|---|
| General → Default branch | 默认分支 | `main` |
| General → Features | Issues / Projects / Discussions | 按团队需要开启；仅作代码托管可关闭 |
| Rules → Rulesets（或 Branches） | 保护 `main` | 禁止直接 push（Require a pull request before merging）、禁止 force push、禁止删除分支、要求状态检查 `backend` / `frontend` 通过 |
| Actions → General | Actions permissions | 允许仓库内的 Actions（Allow select actions 可按需限制为 GitHub 官方 + 已审核的第三方） |
| Actions → General | Workflow permissions | Default 设为 **Read repository contents permission**（最小权限） |
| Security | 漏洞与扫描 | Private vulnerability reporting、Dependabot alerts / security updates、Secret scanning + Push protection（Public 仓库免费；Private 视套餐支持） |
| Environments | 新建 `production` | 自动部署使用，可加 Required reviewers 做人工审批 |
| About | Description / Topics | 建议填写；Topics 如 `django`、`vue3`、`netdevops`、`network-automation` |

## 4. GitHub Actions CI（持续集成）

仓库当前没有 `.github/workflows/` 目录；在本地新建 `.github/workflows/ci.yml` 后提交即可启用。CI 只使用测试占位值，**不读取任何真实业务凭据**。

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

permissions:
  contents: read

jobs:
  backend:
    name: Backend check & tests
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: backend
    env:
      DB_ENGINE: sqlite
      SECRET_KEY: ci-only-dummy-secret-key-not-used-in-production
      DEBUG: "False"
      CELERY_EAGER: "True"
      CAPTCHA_ENABLED: "False"
      OPERATION_LOG_ENABLED: "False"
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: pip
          cache-dependency-path: backend/requirements.txt
      - name: Install dependencies
        run: pip install -r requirements.txt
      - name: Django system check
        run: python manage.py check
      - name: Run tests
        run: python manage.py test tests -v 2

  frontend:
    name: Frontend build
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: frontend
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: "20"
          cache: npm
          cache-dependency-path: frontend/package-lock.json
      - name: Install dependencies
        run: npm ci
      - name: Build
        run: npm run build
```

说明：

- 后端测试默认使用 SQLite，无需启动 MySQL / Redis；如引入依赖外部服务的测试，改为在 workflow 中声明 `services:` 并使用占位凭据。
- 需要真实域控 / 交换机 / 测试库的集成测试不要放到 PR 流水线，可单独建一个 `workflow_dispatch` 的工作流，并把凭据放在受保护的 **Environment secrets** 里。
- 加完 workflow 后，在仓库的 Rules 里把 `backend`、`frontend` 设为必需检查。

## 5. 自动部署到服务器（可选）

先在服务器准备代码目录（例如 `/opt/netops`）并首次配好 `.env`。GitHub 仓库 **Settings → Secrets and variables → Actions** 新增以下 Secret：

| Secret | 说明 |
|---|---|
| `DEPLOY_HOST` | 服务器地址（如 `192.0.2.10` 或域名） |
| `DEPLOY_PORT` | SSH 端口，默认 22 |
| `DEPLOY_USER` | 部署账号（建议专用非 root 账号，加入 docker 组） |
| `DEPLOY_SSH_KEY` | 部署账号的私钥（Ed25519，整个私钥文本；对应公钥放服务器 `~/.ssh/authorized_keys`） |
| `DEPLOY_PATH` | 服务器项目绝对路径，如 `/opt/netops` |

再新增 `.github/workflows/deploy.yml`：

```yaml
name: Deploy

on:
  workflow_dispatch:
  push:
    branches: [main]
    paths:
      - "backend/**"
      - "frontend/**"
      - "services/**"
      - "deploy/**"
      - "docker-compose.yml"

permissions:
  contents: read

concurrency:
  group: production-deploy
  cancel-in-progress: false

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: production
    steps:
      - name: Deploy over SSH
        uses: appleboy/ssh-action@v1
        with:
          host: ${{ secrets.DEPLOY_HOST }}
          port: ${{ secrets.DEPLOY_PORT || 22 }}
          username: ${{ secrets.DEPLOY_USER }}
          key: ${{ secrets.DEPLOY_SSH_KEY }}
          script_stop: true
          script: |
            set -e
            cd "${{ secrets.DEPLOY_PATH }}"
            git pull --ff-only
            docker compose up -d --build
            docker compose ps
            curl -fsS http://127.0.0.1/api/health/ >/dev/null
```

注意事项：

- 服务器需要先以 **部署账号** 克隆仓库（如用 Deploy Key 只读克隆），并保证 `git pull` 无需交互输入密码。
- 线上 `.env`、`backend/config/backup-target-profiles.json` 只保存在服务器，权限设为 `600`，**不要**放进仓库或做成 workflow 明文变量。
- 如果服务器构建前端较慢，可在 CI 中先构建好产物/镜像再推送镜像仓库（GHCR），服务器只做 `docker compose pull && up -d`；按实际条件取舍。
- 建议保留 `environment: production` 并配置审批人，避免每次合并都直接上线。
- SSH host key 可通过 `appleboy/ssh-action` 的 `fingerprint` 参数固定，防止中间人攻击。

## 6. 服务器 `.env` 配置（生产）

```bash
cd /opt/netops
cp .env.example .env
chmod 600 .env
# 生成强随机密钥，填到 SECRET_KEY / 各密码字段
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

必须修改的项：

| 变量 | 说明 |
|---|---|
| `SECRET_KEY` | 至少 50 位随机字符串，每个环境独立 |
| `DEBUG` | `False` |
| `ALLOWED_HOSTS` | 实际访问的域名/IP，逗号分隔 |
| `CORS_ALLOW_ALL` / `CORS_ORIGINS` | 保持 `False`，只列实际管理后台来源 |
| `DB_PASSWORD` / `DB_ROOT_PASSWORD` / `REDIS_PASSWORD` | 强随机口令；并保证 `REDIS_URL`、`CELERY_BROKER_URL`、`CELERY_RESULT_BACKEND` 里的 Redis 密码与 `REDIS_PASSWORD` 一致 |
| `INIT_ADMIN_PASSWORD` | 首次初始化管理员口令；留空则自动生成强口令并只在输出中打印一次 |
| `NETMIKO_USERNAME` / `NETMIKO_PASSWORD` | 设备 SSH 只读采集/备份账号 |
| `LDAP_*`、`AD_*` | 域控地址、Base DN、绑定账号与 OU，按实际环境填写 |
| `ATRUST_*`、`AC_*`、`WLAN_*`、`FEISHU_*` | 控制器/无线审计/飞书授权源，按需配置，未启用可留空 |
| `WLAN_SMTP_*` | 告警/提醒邮件 SMTP，未启用可留空 |

**数据库初始化注意**：MySQL 首次创建数据卷时会执行 `deploy/mysql-init/01-databases.sql` 创建应用账号，脚本里的占位口令需与你 `.env` 的 `DB_PASSWORD` 保持一致（或首次启动前修改脚本）；该脚本只在空数据目录首次启动时执行，已有数据卷后修改 `.env` 密码需同时在 MySQL 内执行 `ALTER USER`。

配置非默认厂商（如飞塔 / Aruba）的备份账号：复制模板 `backend/config/backup-target-profiles.example.json` 为 `backend/config/backup-target-profiles.json`，填写实际目标与凭据，`chmod 600`，属主与容器运行用户一致（或 `root:root 0600` 并确认容器可读）。

启动与更新：

```bash
# 首次/更新：先构建前端产物或让 compose 构建镜像（按 compose 配置）
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1/api/health/
```

- 对外只需暴露前端 80（或 443）端口；MySQL、Redis、后端服务不直接暴露公网。
- 如需 HTTPS，在前面加 Nginx / 负载均衡反向代理并配置证书，同时把 HTTPS 域名补进 `ALLOWED_HOSTS`、`CORS_ORIGINS`。

## 7. 日常开发与发布流程

1. 从 `main` 切功能分支：`git checkout -b feat/xxx`。
2. 提交并推送：`git push -u origin feat/xxx`，在 GitHub 发起 Pull Request。
3. 等 CI（`backend`、`frontend`）通过，Review 后 Squash merge 回 `main`。
4. 里程碑发布打 tag：
   ```bash
   git tag -a v1.0.0 -m "First public release"
   git push origin v1.0.0
   ```
5. 手工触发部署（Actions → Deploy → Run workflow），或由 `main` 更新自动触发。

回滚建议：小问题直接 `git revert <commit>` 再走一次部署；配置/迁移导致的问题可 `git checkout <上一个 tag>` 后重新 `docker compose up -d --build`，操作数据库迁移前先备份：

```bash
docker compose exec -T mysql mysqldump -u root -p"$DB_ROOT_PASSWORD" --single-transaction --routines --triggers netops > backup_$(date +%F_%H%M).sql
```

## 8. 安全配置清单

- [ ] 仓库内无 `.env`、私钥、`backup-target-profiles.json`、数据库文件、日志、构建产物（`.gitignore` 已覆盖，仍建议每次 PR 留意 `git status`）。
- [ ] `SECRET_KEY`、数据库/Redis 口令、管理员初始口令均已改为强随机值，未使用示例占位符。
- [ ] `.env`、`backup-target-profiles.json` 权限为 `600`，仅部署账号可读。
- [ ] `DEBUG=False`，`ALLOWED_HOSTS` 为有限白名单，`CORS` 仅允许实际后台域名。
- [ ] 设备 SSH / AD 绑定账号为最小权限只读账号；不要在多个系统复用同一密码。
- [ ] GitHub 启用 Secret scanning + Push protection、Dependabot alerts，main 分支开启保护与必需检查。
- [ ] 定期用本地扫描复核（可选）：
  ```bash
  docker run --rm -v "$PWD:/repo" zricethezav/gitleaks:latest detect -s /repo --no-banner
  ```
- [ ] 若凭据泄露：立即轮换 → 用 `git filter-repo`/BFG 清除历史 → 强制推送并通知协作者重新克隆。

## 9. 常见问题

| 现象 | 原因与处理 |
|---|---|
| `Permission denied (publickey)` | SSH 公钥未加到 GitHub，或 remote 用错地址；`ssh -T git@github.com` 排查，或临时改用 HTTPS + PAT |
| `! [rejected] main -> main (fetch first)` | 远端已有新提交；`git pull --rebase origin main` 后重推（不要在受保护分支强推） |
| Actions 没触发 | 确认 workflow 在默认分支的 `.github/workflows/` 下、YAML 缩进正确、仓库已启用 Actions、触发分支/路径匹配 |
| `npm ci` 报 lock 不一致 | 本地执行 `npm install` 更新 `package-lock.json` 并提交，或暂时改用 `npm install` |
| 构建时镜像拉取失败 | `Dockerfile.prod` 使用了国内镜像代理地址，海外构建可改回官方 `python:3.11-slim` / `nginx:1.27-alpine` / `node:20-alpine` |
| 页面 502 / 跨域报错 | 检查 `ALLOWED_HOSTS`、`CORS_ORIGINS` 是否含实际访问地址，以及前端/后端容器是否 healthy |
| 登录失败 / 初始管理员不知道密码 | 首次 `init_data` 输出中只打印一次自动生成的密码；或重设：`docker compose exec backend python manage.py changepassword admin` |
| 备份失败提示 `credentials` | 对应厂商未配置授权 SSH 账号，检查 `backup-target-profiles.json` 与 `.env` 的 `NETMIKO_*` |
| 配置备份不执行 | 确认设备未被标记「免备份」、有管理 IP、定时任务与 worker/beat 容器正常运行 |
