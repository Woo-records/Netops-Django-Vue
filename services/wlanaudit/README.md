# 无线设备非法接入检测系统

通过比对 **MySQL无线数据库** 与 **飞书多维表格授权白名单**，多维度精准识别非法接入的电脑设备（Windows / macOS），每日定时输出审计报告。

## 核心能力

- **多源数据比对**：MySQL（Aruba无线数据） vs 飞书多维表格（授权白名单）
- **多维度OS识别**（加权打分，精准度优先）：
  - 端口扫描（权重0.90）：445/139/3389=Windows，3283/62089=macOS
  - DB device_type（权重0.90）：AC控制器识别结果
  - TTL探测（权重0.80）：128=Windows，64=Linux/macOS，255=网络设备
  - MAC OUI厂商（权重0.60）：Apple/Intel/Dell/Samsung等厂商前缀
- **智能过滤**：自动排除 Linux/Android/iOS/网络设备，只保留电脑设备
- **风险分级**：critical（端口特征明显）/ high（TTL/MAC判定）/ medium（N/A待复核）/ low
- **定时自动化**：Linux cron每日定时执行，邮件+本地报告双输出

## 快速开始

### 1. 环境要求

- Python 3.8+
- Linux服务器（需能访问MySQL、内网无线设备IP）
- 网络：服务器需能ping通内网设备、能访问飞书API（如用API模式）

### 2. 部署

```bash
# 上传项目到Linux服务器
scp -r wireless_device_audit/ user@server:/opt/

# 在服务器上执行
cd /opt/wireless_device_audit
bash deploy.sh          # 创建venv、装依赖、测试运行
```

### 3. 配置

编辑 `config.py`，修改以下关键配置：

```python
# MySQL配置（必填）
DB_CONFIG = {
    "host": "192.0.2.1",
    "port": 3306,
    "user": "root",
    "password": "xxx",
    "database": "sys",
    "table": "aruba_global_users",
    "time_field": "",          # 有时间字段填字段名，没有留空查全表
    "recent_minutes": 10,
}

# 飞书配置（必填）
FEISHU_CONFIG = {
    "mode": "api",             # api=自动读取 / csv=手动导出CSV
    "app_id": "cli_xxx",       # api模式必填
    "app_secret": "xxx",       # api模式必填
    "app_token": "xxx",        # api模式必填
    "table_id": "xxx",         # api模式必填
    "mac_field": "mac",
    "csv_path": "...",         # csv模式填本地CSV路径
}

# 邮件配置（可选）
SMTP_CONFIG = {
    "enabled": True,
    "host": "smtp.qq.com",
    "port": 465,
    "username": "noreply@example.com",
    "password": "授权码",
    "from_addr": "noreply@example.com",
    "to_addrs": ["admin@example.com"],
}
```

### 4. 测试

```bash
# 模拟数据测试（不连数据库/飞书，验证全流程）
python main.py --test --no-mail

# 真实数据测试（连MySQL+飞书，不发邮件）
python main.py --no-mail

# 正式运行
python main.py
```

### 5. 配置定时任务

```bash
bash cron_setup.sh                  # 默认每天9点
bash cron_setup.sh "0 8,18 * * *"   # 每天8点和18点
```

## 项目结构

```
wireless_device_audit/
├── config.py                  # 配置文件（修改这里）
├── main.py                    # 主程序入口
├── requirements.txt           # Python依赖
├── deploy.sh                  # 部署脚本
├── cron_setup.sh              # cron配置脚本
├── modules/                   # 核心模块
│   ├── db_reader.py           # MySQL读取
│   ├── feishu_reader.py       # 飞书多维表格读取(api+csv)
│   ├── mac_oui_lookup.py      # MAC厂商识别
│   ├── ttl_detector.py        # TTL探测
│   ├── port_scanner.py        # 端口扫描
│   ├── os_detector.py         # OS识别加权引擎
│   ├── comparator.py          # 比对与非法判定
│   ├── reporter.py            # HTML/CSV报告生成
│   └── mailer.py              # 邮件发送
├── test/
│   └── mock_data.py           # 模拟数据(测试用)
├── data/oui/                  # OUI数据库缓存
└── output/
    ├── reports/               # HTML/CSV报告
    ├── logs/                  # 运行日志
    └── samples/               # 示例CSV
```

## OS识别决策逻辑

### 加权打分机制

每个维度给出 `(os, confidence 0-100, source)` 三元组，按来源权重加权累加：

| 来源 | 权重 | 说明 |
|------|------|------|
| port_scan | 0.90 | 端口特征最可靠（445/3389=Win铁证） |
| db_device_type | 0.90 | 数据库AC识别结果 |
| ttl | 0.80 | TTL探测（128=Win明确） |
| mac_oui | 0.60 | MAC厂商（参考性，Apple最明确） |

**最终OS = 总分最高的那个**，置信度 = 总分/100。

### unix_like 细化

TTL=64 会给出 `unix_like`（Linux/macOS/iOS/Android都可能是64），需结合MAC厂商细化：
- MAC厂商是 **Apple** → 归入 `macos`
- MAC厂商是 **手机厂商**(Samsung/Huawei/Xiaomi等) → 归入 `android`/`ios`
- 其他 → 归入 `linux`

### 风险分级

| 等级 | 条件 | 含义 |
|------|------|------|
| critical | Win/macOS + 端口特征明显 + 置信度≥70% | 高危，确认非法接入电脑 |
| high | Win/macOS + TTL/MAC判定 + 置信度≥50% | 中高，端口未开放但OS明确 |
| medium | OS=N/A，无法明确判定 | 中，需人工复核 |
| low | 手机/网络设备（已被排除） | 低，可忽略 |

## 飞书多维表格配置说明

### API模式（推荐，自动化）

1. 在[飞书开放平台](https://open.feishu.cn/)创建自建应用
2. 添加"多维表格"应用权限：`bitable:app:readonly`、`bitable:app`
3. 获取 App ID 和 App Secret
4. 打开多维表格，从URL获取 `app_token` 和 `table_id`：
   ```
   https://xxx.feishu.cn/base/{app_token}/table/{table_id}
   ```
5. 把应用添加为多维表格的协作者（需读权限）
6. 填入 `config.py` 的 `FEISHU_CONFIG`

### CSV模式（测试用）

1. 在飞书多维表格点"导出" → CSV
2. 把CSV放到 `output/samples/feishu_authorized.csv`
3. `FEISHU_CONFIG.mode = "csv"`

## 常见问题

### Q: MySQL表没有时间字段，怎么实现"最近10分钟"过滤？
A: 如果表是Aruba控制器每10分钟同步的当前在线快照，直接查全表即可。`config.py` 里 `time_field` 留空，`full_table_if_no_time = True`。

### Q: 端口扫描很慢怎么办？
A: 调整 `PORT_SCAN_CONFIG.timeout`（默认1.5秒）和 `max_workers`（默认50）。系统只对非授权设备扫描，已授权设备不扫描。

### Q: TTL探测失败怎么办？
A: Linux服务器需允许ping出站。检查iptables/firewalld。TTL失败不影响其他维度识别。

### Q: 如何调整OS识别的敏感度？
A: 修改 `config.py` 的 `OS_DETECTION_WEIGHTS.source_weights` 调整各维度权重。

### Q: 报告保留多久？
A: `REPORT_CONFIG.retain_days = 30`，可修改。日志保留7天。

## 命令行参数

```
python main.py --test         # 模拟数据测试
python main.py --skip-scan    # 跳过TTL和端口扫描（快速比对）
python main.py --no-mail      # 不发邮件
python main.py --verbose      # 详细日志
python main.py --only-db      # 只读DB不读飞书（调试用）
```
