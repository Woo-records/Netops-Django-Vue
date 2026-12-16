# Linux 部署指南

> 从零到每日自动出报告的完整步骤。按顺序执行即可。

---

## 一、环境要求

| 项目 | 要求 | 检查命令 |
|------|------|----------|
| OS | Linux（CentOS 7+ / Ubuntu 18+ / Debian 10+） | `cat /etc/os-release` |
| Python | 3.8+ | `python3 --version` |
| 网络 | 能访问MySQL 192.0.2.1:3306 | `mysql -h 192.0.2.1 -P 3306 -u root -p` |
| 网络 | 能ping通内网无线设备IP（192.0.2.x） | `ping 192.0.2.46` |
| 网络 | 能访问飞书API（open.feishu.cn） | `curl -s https://open.feishu.cn` |
| 权限 | 部署用户有crontab权限 | `crontab -l` |

---

## 二、部署步骤

### Step 1: 上传项目到服务器

```bash
# 方式A: scp上传（从你的Windows/Mac执行）
scp -r wireless_device_audit/ deployuser@linux-server:/opt/

# 方式B: 如果服务器有git，直接clone后修改config.py
# 方式C: 打包zip上传后解压
zip -r wireless_device_audit.zip wireless_device_audit/
scp wireless_device_audit.zip deployuser@linux-server:/opt/
# 服务器上解压
ssh deployuser@linux-server
cd /opt && unzip wireless_device_audit.zip
```

### Step 2: 安装依赖

```bash
cd /opt/wireless_device_audit
bash deploy.sh
```

`deploy.sh` 会自动完成：创建venv → 安装pip依赖 → 模拟数据测试运行。

**看到以下输出说明安装成功**：
```
审计完成汇总:
  DB设备总数:    16
  非授权设备:    5
部署完成!
```

### Step 3: 修改 config.py（核心，见下方第四节）

```bash
vi config.py
# 或用nano
nano config.py
```

### Step 4: 真实数据测试

```bash
# 先用 --no-mail 跑一次，确认数据读取和报告生成正常
/opt/wireless_device_audit/venv/bin/python /opt/wireless_device_audit/main.py --no-mail

# 检查报告
ls -lt /opt/wireless_device_audit/output/reports/
# 打开最新的HTML报告确认结果
```

### Step 5: 配置定时任务

```bash
cd /opt/wireless_device_audit
bash cron_setup.sh                    # 默认每天9点
bash cron_setup.sh "0 8,18 * * *"     # 自定义：每天8点和18点
bash cron_setup.sh "0 9 * * 1-5"      # 自定义：工作日9点
```

### Step 6: 验证定时任务

```bash
# 查看已配置的cron
crontab -l

# 查看运行日志（定时任务执行后）
tail -f /opt/wireless_device_audit/output/logs/cron.log
```

---

## 三、config.py 修改指南（逐项详解）

### 3.1 MySQL 配置（必填）

```python
DB_CONFIG = {
    "host": "192.0.2.1",        # ✅ 已填，确认IP正确
    "port": 3306,               # ✅ 已填，确认端口正确
    "user": "root",             # ⚠️ 建议创建专用只读账号，不用root
    "password": "#12345",       # ⚠️ 确认密码正确
    "database": "sys",          # ✅ 已填
    "table": "aruba_global_users",  # ✅ 已填
    "fields": {                 # ✅ 已填，表结构字段映射
        "ip": "ip",
        "mac": "mac",
        "name": "name",
        "ap_name": "ap_name",
        "essid": "essid",
        "device_type": "device_type",
    },
    "time_field": "",           # ⚠️ 重点！见下方说明
    "recent_minutes": 10,
    "full_table_if_no_time_field": True,
}
```

**`time_field` 注意点**：

| 情况 | 怎么填 | 说明 |
|------|--------|------|
| 表有 `update_time` / `last_seen` 等时间字段 | `"time_field": "update_time"` | 只查最近10分钟数据，精准 |
| 表没有时间字段（当前情况） | `"time_field": ""` | 查全表，假设表是10分钟同步的在线快照 |

**如何确认表里有没有时间字段**：
```sql
DESC aruba_global_users;
-- 或
SHOW COLUMNS FROM aruba_global_users;
```
如果看到 `datetime` / `timestamp` 类型的字段（如 `update_time`、`last_seen`、`created_at`），填到 `time_field` 里。

**安全建议**：创建专用只读账号替代root：
```sql
CREATE USER 'audit_reader'@'%' IDENTIFIED BY '你的密码';
GRANT SELECT ON sys.aruba_global_users TO 'audit_reader'@'%';
FLUSH PRIVILEGES;
```

### 3.2 飞书配置（必填，二选一）

#### 方式A: API模式（推荐，全自动）

```python
FEISHU_CONFIG = {
    "mode": "api",             # ← 改为 api
    "app_id": "cli_xxxxxxxxx", # ← 填飞书应用App ID
    "app_secret": "xxxxxxxx",  # ← 填飞书应用App Secret
    "app_token": "xxxxxxxx",   # ← 填多维表格app_token
    "table_id": "xxxxxxxx",    # ← 填多维表格table_id
    "mac_field": "mac",        # ← 确认飞书表格里MAC字段名
    "csv_path": "...",         # API模式下不用管
}
```

**获取App ID / App Secret**：
1. 打开 https://open.feishu.cn/ → 登录 → 创建企业自建应用
2. 应用名称随意（如"无线设备审计"）
3. 在"凭证与基础信息"页获取 `App ID` 和 `App Secret`
4. 在"权限管理"里添加权限：`bitable:app:readonly`（多维表格只读）
5. **发布应用**（需要管理员审批）

**获取 app_token / table_id**：
1. 打开你的飞书多维表格
2. 看浏览器地址栏URL：
   ```
   https://xxx.feishu.cn/base/XXXXXXXXXXXXXX/table/YYYYYYYY
                                        ↑ app_token      ↑ table_id
   ```
3. `app_token` 是 `/base/` 后面那串，`table_id` 是 `/table/` 后面那串

**关键步骤**：把应用添加为多维表格的协作者：
1. 打开多维表格 → 右上角"..." → "添加协作者"
2. 搜索你创建的应用名称 → 添加 → 给"可阅读"权限

#### 方式B: CSV模式（快速测试用）

```python
FEISHU_CONFIG = {
    "mode": "csv",             # ← 保持 csv
    "csv_path": "/opt/wireless_device_audit/output/samples/feishu_authorized.csv",
    # 其他字段不用管
}
```

从飞书多维表格导出CSV：
1. 打开多维表格 → 右上角"..." → "导出" → "CSV"
2. 上传到服务器：`scp feishu_authorized.csv deployuser@server:/opt/wireless_device_audit/output/samples/`
3. 确认CSV里有 `mac` 列（列名不叫mac的话，改 `mac_field` 配置）

**CSV模式缺点**：每次飞书表格更新后需手动重新导出。建议正式环境用API模式。

### 3.3 SMTP邮件配置（选填，不填就只生成本地报告）

```python
SMTP_CONFIG = {
    "enabled": False,          # ← 改为 True 启用邮件
    "host": "smtp.qq.com",     # ← SMTP服务器
    "port": 465,               # ← 465=SSL / 587=STARTTLS
    "use_ssl": True,           # ← QQ/163用True(465端口)
    "username": "noreply@example.com",  # ← 发件邮箱
    "password": "授权码",       # ← ⚠️ 不是邮箱密码！是SMTP授权码
    "from_addr": "noreply@example.com", # ← 发件人地址（同username）
    "to_addrs": ["admin@example.com"],  # ← 收件人列表
    "subject_prefix": "[无线设备审计]",
}
```

**常见邮箱SMTP配置**：

| 邮箱 | host | port | use_ssl | password说明 |
|------|------|------|---------|-------------|
| QQ邮箱 | smtp.qq.com | 465 | True | 在QQ邮箱设置→账户→开启SMTP→获取授权码 |
| 163邮箱 | smtp.163.com | 465 | True | 在163邮箱设置→POP3/SMTP→开启→设置授权码 |
| 企业微信邮箱 | smtp.exmail.qq.com | 465 | True | 用邮箱密码（非授权码） |
| Gmail | smtp.gmail.com | 587 | False | 需应用专用密码 |

**如果暂时不配邮件**：保持 `enabled: False`，报告会生成在 `output/reports/` 目录，通过cron定期生成，你可以定期去看。

### 3.4 端口扫描配置（一般不用改）

```python
PORT_SCAN_CONFIG = {
    "ports": { 445, 139, 3389, 5900, 3283, 62089, 22 },
    "timeout": 1.5,        # 单端口超时，网络慢可加到3秒
    "max_workers": 50,     # 并发数，设备多可加到100
}
```

### 3.5 运行模式配置（按需调整）

```python
RUN_MODE = {
    "enable_ttl_detect": True,     # TTL探测，需服务器能ping出站
    "enable_port_scan": True,      # 端口扫描，需服务器能访问设备IP
    "port_scan_batch_size": 100,   # 批量扫描上限
    "include_unreachable": True,   # 探测失败的设备是否纳入报告
}
```

---

## 四、飞书API配置完整步骤（图文版）

```
1. 创建应用
   open.feishu.cn → 开发者后台 → 创建企业自建应用
   应用名: 无线设备审计
   应用描述: 读取授权设备白名单

2. 获取凭证
   应用详情 → 凭证与基础信息
   → 复制 App ID (cli_xxxxx)
   → 复制 App Secret (xxxxx)

3. 添加权限
   应用详情 → 权限管理 → 开通权限
   → 搜索 "bitable"
   → 勾选 "查看、评论、编辑和管理多维表格(bitable:app)"
   → 或只勾选 "查看多维表格(bitable:app:readonly)"

4. 发布应用
   应用详情 → 版本管理与发布 → 创建版本 → 申请发布
   → 需要企业管理员审批通过

5. 获取表格token
   打开你的多维表格 → 看浏览器URL
   https://xxx.feishu.cn/base/AAAABBBBCCCC/table/DDDDEEEE
   → app_token = AAAABBBBCCCC
   → table_id = DDDDEEEE

6. 添加协作者（关键！不加这步API会报权限错误）
   多维表格 → 右上角"..." → 添加协作者
   → 搜索应用名 "无线设备审计"
   → 权限选 "可阅读"

7. 填入config.py
   FEISHU_CONFIG = {
       "mode": "api",
       "app_id": "cli_xxxxx",
       "app_secret": "xxxxx",
       "app_token": "AAAABBBBCCCC",
       "table_id": "DDDDEEEE",
       "mac_field": "mac",
   }

8. 测试
   /opt/wireless_device_audit/venv/bin/python /opt/wireless_device_audit/main.py --no-mail
   → 日志里看到 "从飞书多维表格读取到 N 条授权记录" 就成功了
```

---

## 五、Cron 定时配置

### 常用时间表达式

| 需求 | 表达式 | 命令 |
|------|--------|------|
| 每天9点 | `0 9 * * *` | `bash cron_setup.sh` |
| 每天8点和18点 | `0 8,18 * * *` | `bash cron_setup.sh "0 8,18 * * *"` |
| 每2小时 | `0 */2 * * *` | `bash cron_setup.sh "0 */2 * * *"` |
| 工作日9点 | `0 9 * * 1-5` | `bash cron_setup.sh "0 9 * * 1-5"` |
| 每天9点和13点 | `0 9,13 * * *` | `bash cron_setup.sh "0 9,13 * * *"` |

### 管理命令

```bash
# 查看当前cron任务
crontab -l

# 手动编辑cron
crontab -e

# 删除本项目的cron任务
crontab -l | grep -v 'main.py' | crontab -

# 查看执行日志
tail -f /opt/wireless_device_audit/output/logs/cron.log

# 查看最新报告
ls -lt /opt/wireless_device_audit/output/reports/ | head -5
```

---

## 六、验证与排查

### 6.1 部署后验证清单

```bash
cd /opt/wireless_device_audit

# 1. 模拟数据测试（不依赖外部服务）
venv/bin/python main.py --test --no-mail
# 预期：生成报告，5台非授权设备

# 2. 只测MySQL连接（不读飞书、不扫描）
venv/bin/python main.py --only-db --skip-scan --no-mail
# 预期：日志显示 "从MySQL读取到 N 台设备"

# 3. 测飞书API连接
venv/bin/python -c "
import sys; sys.path.insert(0,'.')
from config import FEISHU_CONFIG
from modules.feishu_reader import FeishuReader
r = FeishuReader(FEISHU_CONFIG).fetch_authorized_macs()
print(f'飞书授权设备: {len(r)} 台')
for d in r[:3]: print(d)
"
# 预期：显示授权设备数量和前3条

# 4. 测TTL探测（需服务器能ping通设备）
venv/bin/python -c "
import sys; sys.path.insert(0,'.')
from config import TTL_CONFIG
from modules.ttl_detector import TTLDetector
r = TTLDetector(TTL_CONFIG).detect('192.0.2.46')
print(f'reachable={r[\"reachable\"]} ttl={r[\"ttl\"]} os={r[\"os_hint\"]}')
"
# 预期：reachable=True, ttl=64或128

# 5. 完整运行
venv/bin/python main.py --no-mail
# 预期：生成完整报告
```

### 6.2 常见问题排查

| 问题 | 原因 | 解决 |
|------|------|------|
| MySQL连接失败 | 网络/密码/权限 | `mysql -h 192.0.2.1 -u root -p` 手动测 |
| 飞书API报99991663 | 应用未发布或未加协作者 | 完成第四节step4和step6 |
| 飞书API报1254030 | 无多维表格权限 | 把应用加为表格协作者（step6） |
| TTL探测全失败 | 服务器防火墙挡ICMP | `sudo firewall-cmd --add-service=icmp` 或 `iptables -A OUTPUT -p icmp -j ACCEPT` |
| 端口扫描全超时 | 服务器无法访问设备IP | 确认服务器和无线客户端在同一可达网络 |
| cron不执行 | venv路径不对 | 确认 `/opt/wireless_device_audit/venv/bin/python` 存在 |
| cron执行但无报告 | 脚本报错 | `cat /opt/wireless_device_audit/output/logs/cron.log` 看错误 |
| 邮件发送失败 | SMTP授权码/端口 | 先用 `--no-mail` 跑通，再排查邮件 |

### 6.3 日志查看

```bash
# 当天运行日志
cat /opt/wireless_device_audit/output/logs/run_$(date +%Y%m%d).log

# cron执行日志
tail -100 /opt/wireless_device_audit/output/logs/cron.log

# 最新报告
ls -lt /opt/wireless_device_audit/output/reports/ | head -5
```

---

## 七、最小化配置清单（只改这些就能跑）

如果你只想最快跑起来，只需改 `config.py` 这几处：

```
1. DB_CONFIG.password          → 确认MySQL密码正确
2. DB_CONFIG.time_field        → 如果表有时间字段就填，没有留空
3. FEISHU_CONFIG.mode          → 先用 "csv" 测试
4. FEISHU_CONFIG.csv_path      → 指向你的授权CSV文件路径
```

这4处改完后执行：
```bash
venv/bin/python main.py --no-mail
```

能跑通后再逐步切换飞书API模式、配邮件、配cron。
