# -*`- coding: utf-8 -*-
"""
无线设备非法接入检测系统 - 配置文件
====================================
所有配置集中管理。修改本文件即可适配不同环境。
"""

import os

# ============== 环境变量覆盖（P3-9：去除明文凭据，允许按环境注入）==============
def _env_str(key, default=""):
    v = os.getenv(key)
    return default if v is None or v == "" else str(v)


def _env_int(key, default):
    try:
        return int(os.getenv(key) or default)
    except (TypeError, ValueError):
        return default


# ============== 路径配置 ==============
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUI_DIR = os.path.join(DATA_DIR, "oui")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
REPORT_DIR = os.path.join(OUTPUT_DIR, "reports")
LOG_DIR = os.path.join(OUTPUT_DIR, "logs")
SAMPLE_DIR = os.path.join(OUTPUT_DIR, "samples")

# ============== MySQL 配置 ==============
DB_CONFIG = {
    "host": _env_str("DB_HOST", "mysql"),
    "port": _env_int("DB_PORT", 3306),
    "user": _env_str("DB_USER", "root"),
    "password": _env_str("DB_PASSWORD", ""),          # 由环境注入，不再硬编码
    "database": _env_str("WLAN_DB_NAME", "sys"),
    "table": _env_str("WLAN_DB_TABLE", "aruba_global_users"),

    # 表结构字段映射（根据实际表结构调整）
    "fields": {
        "ip": "ip",
        "mac": "mac",
        "name": "name",
        "ap_name": "ap_name",
        "essid": "essid",
        "device_type": "device_type",
    },
    # 时间字段（用于"最近10分钟"过滤）
    # 如果表里有更新时间字段，填字段名；没有则留空，将查全表
    "time_field": "collected_at",  # 你的表有 collected_at 字段，不要留空
    # 只筛查最近 N 分钟内更新的记录（配合 time_field 使用）
    "recent_minutes": 10,
    # 如果 time_field 为空，是否查全表（即假设表本身就是当前在线快照）
    "full_table_if_no_time_field": True,
    # ESSID 过滤：只查指定SSID的设备（多个SSID用逗号分隔，留空=查全部SSID）
    # 只筛查指定 SSID 的设备（多个用逗号分隔，留空=全部）；按实际 SSID 配置
    "essid_filter": _env_str("WLAN_ESSID_FILTER", "Corp-WiFi"),
}

# ============== 飞书多维表格配置（可选授权源）==============
# 凭据一律通过环境变量 / 本地配置注入，不要写进源码或提交到版本库
FEISHU_CONFIG = {
    # 读取模式： "api" 或 "csv"
    "mode": _env_str("FEISHU_MODE", "api"),
    # --- API 模式配置 ---
    "app_id": _env_str("FEISHU_APP_ID", ""),
    "app_secret": _env_str("FEISHU_APP_SECRET", ""),
    "app_token": _env_str("FEISHU_APP_TOKEN", ""),
    "table_id": _env_str("FEISHU_TABLE_ID", ""),
    "mac_field": "MAC地址",
    # --- 授权源（多表合并）：同一 app_token 下的多张表一起作为授权白名单 ---
    # require 为字段过滤条件，只有全部命中才计入授权；为空表示整表可信。
    "authorized_tables": [
        {"name": "授权设备表", "table_id": _env_str("FEISHU_TABLE_ID", ""),
         "mac_field": "MAC地址", "require": {}},
    ],
    # --- CSV 模式配置 ---
    "csv_path": _env_str("FEISHU_CSV_PATH", os.path.join(SAMPLE_DIR, "feishu_authorized.csv")),
}

# ============== 无线终端 IP 归属过滤 ==============
# 同一 MAC 在控制器里可能同时出现公网地址、IPv6、DNS/网关网段地址。
# 只保留内网终端地址；地址池/DNS 管理网段可通过排除列表过滤，按实际环境修改。
IP_ALLOWED_NETWORKS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
IP_EXCLUDE_NETWORKS = []

# ============== OS 识别权重配置 ==============
# 多维度加权打分，置信度 0-100
# 最终输出终端类型：phone(手机) / computer(电脑) / other(其他)
#
# 权重设计原则（核心目的：识别私人电脑接入）：
# - 端口扫描/TTL 是硬证据，不受设备防火墙外的因素影响
# - hostname 有参考价值但可被用户修改/伪造
# - MAC OUI 在LAA随机MAC时失效，仅作辅助
# - DB device_type 是AC控制器识别，精度有限（可能把iPhone误判为Win），
#   仅作辅助参考，不能单独支撑电脑判定
OS_DETECTION_WEIGHTS = {
    # 数据来源权重（数据可信度）
    "source_weights": {
        "port_scan": 0.95,        # 端口特征（最可靠，445/3389=Win铁证）
        "ttl": 0.85,              # TTL探测（128=Win明确，不受应用层防火墙影响）
        "hostname": 0.70,         # hostname启发式（可参考但可伪造）
        "mac_oui": 0.50,           # MAC厂商前缀（LAA随机MAC会失效）
        "db_device_type": 0.30,    # AC识别结果（精度有限，仅辅助参考，不作为主要判定依据）
    },
    # TTL 值到 OS 的映射
    "ttl_mapping": {
        # Windows 系列
        (125, 130): {"os": "windows", "confidence": 85, "note": "Windows默认TTL=128"},
        # Linux/Unix/macOS/iOS/Android
        (55, 70): {"os": "unix_like", "confidence": 70, "note": "Linux/macOS/iOS/Android默认TTL=64"},
        # 某些网络设备/Solaris
        (245, 255): {"os": "network_device", "confidence": 75, "note": "网络设备或Solaris，TTL=255"},
    },
    # MAC OUI 厂商到 OS 倾向的映射规则（仅作参考，LAA随机MAC会失效）
    "oui_vendor_rules": {
        "windows_likely": ["Intel", "Realtek", "Dell", "HP", "Lenovo", "ASUS", "Acer", "Microsoft", "MSI", "Gigabyte"],
        "macos_likely": ["Apple"],
        "mobile_likely": ["Murata", "Samsung", "Xiaomi", "Huawei", "OPPO", "vivo", "OnePlus", "Honor", "Google", "Motorola", "LG", "Sony Mobile"],
        "network_device": ["Cisco", "Huawei Tech", "H3C", "Juniper", "Aruba", "Ruijie", "TP-Link Tech", "MikroTik", "Tenda"],
    },
    # hostname 启发式规则（name字段含关键词时判定终端类型）
    # 用于解决：AC误识别(device_type不准) + iPhone LAA随机MAC查不到OUI
    "hostname_rules": {
        "phone_keywords": ["iphone", "ipad", "phone", "android", "pixel", "samsung",
                           "huawei", "xiaomi", "redmi", "oppo", "vivo", "honor",
                           "oneplus", "meizu", "realme"],
        "computer_keywords": ["pc", "desktop", "laptop", "thinkpad", "macbook",
                              "imac", "windows", "workstation", "server"],
    },
}

# ============== 终端类型映射 ==============
# 最终输出简化为：phone(手机) / computer(电脑) / other(其他)
TERMINAL_TYPE_MAP = {
    "ios": "phone", "android": "phone",
    "windows": "computer", "macos": "computer",
    "linux": "other", "network_device": "other", "iot": "other",
    "unknown": "unknown",  # 需进一步判定
}

# ============== 端口扫描配置 ==============
PORT_SCAN_CONFIG = {
    # 待扫描端口及其特征含义
    # 分类：windows(铁证) / macos(强特征) / phone(手机) / multi(多平台弱信号)
    "ports": {
        # === Windows 铁证端口（任一开放=Windows确认）===
        135:   {"os": "windows", "confidence": 85, "category": "windows", "name": "RPC", "note": "Windows RPC端点映射，Win特有"},
        137:   {"os": "windows", "confidence": 80, "category": "windows", "name": "NetBIOS-NS", "note": "NetBIOS名称服务，Win特有"},
        138:   {"os": "windows", "confidence": 80, "category": "windows", "name": "NetBIOS-DGM", "note": "NetBIOS数据报，Win特有"},
        139:   {"os": "windows", "confidence": 85, "category": "windows", "name": "NetBIOS-SSN", "note": "NetBIOS会话，Win特有"},
        445:   {"os": "windows", "confidence": 90, "category": "windows", "name": "SMB", "note": "Windows文件共享，最强Win特征"},
        3389:  {"os": "windows", "confidence": 90, "category": "windows", "name": "RDP", "note": "Windows远程桌面"},
        7680:  {"os": "windows", "confidence": 85, "category": "windows", "name": "WUDO", "note": "Win10+更新传递优化，Win10/11特有"},

        # === macOS 强特征端口 ===
        3283:  {"os": "macos", "confidence": 85, "category": "macos", "name": "ARD", "note": "Apple Remote Desktop，macOS特有"},
        5900:  {"os": "macos", "confidence": 70, "category": "macos", "name": "ScreenSharing", "note": "macOS屏幕共享/VNC，macOS默认开"},
        62089: {"os": "macos", "confidence": 80, "category": "macos", "name": "macOS-sync", "note": "macOS同步/ARD管理服务"},
        631:   {"os": "macos", "confidence": 60, "category": "macos", "name": "CUPS", "note": "打印服务，macOS/Linux默认开"},
        88:    {"os": "macos", "confidence": 55, "category": "macos", "name": "Kerberos", "note": "macOS Server/AD环境"},

        # === 手机特征端口（WiFi上偶尔可达，不开放不代表不是手机）===
        62078: {"os": "ios", "confidence": 75, "category": "phone", "name": "lockdownd", "note": "iPhone同步服务，偶尔WiFi可达"},

        # === 通用服务端口（仅记录实际开放的端口用于展示，confidence=0 不参与OS判定）===
        21:    {"os": "service", "confidence": 0, "category": "service", "name": "FTP", "note": "通用服务端口，仅作展示证据"},
        23:    {"os": "service", "confidence": 0, "category": "service", "name": "Telnet", "note": "通用服务端口，仅作展示证据"},
        25:    {"os": "service", "confidence": 0, "category": "service", "name": "SMTP", "note": "通用服务端口，仅作展示证据"},
        53:    {"os": "service", "confidence": 0, "category": "service", "name": "DNS", "note": "通用服务端口，仅作展示证据"},
        80:    {"os": "service", "confidence": 0, "category": "service", "name": "HTTP", "note": "通用服务端口，仅作展示证据"},
        110:   {"os": "service", "confidence": 0, "category": "service", "name": "POP3", "note": "通用服务端口，仅作展示证据"},
        143:   {"os": "service", "confidence": 0, "category": "service", "name": "IMAP", "note": "通用服务端口，仅作展示证据"},
        389:   {"os": "service", "confidence": 0, "category": "service", "name": "LDAP", "note": "通用服务端口，仅作展示证据"},
        443:   {"os": "service", "confidence": 0, "category": "service", "name": "HTTPS", "note": "通用服务端口，仅作展示证据"},
        465:   {"os": "service", "confidence": 0, "category": "service", "name": "SMTPS", "note": "通用服务端口，仅作展示证据"},
        587:   {"os": "service", "confidence": 0, "category": "service", "name": "Submission", "note": "通用服务端口，仅作展示证据"},
        993:   {"os": "service", "confidence": 0, "category": "service", "name": "IMAPS", "note": "通用服务端口，仅作展示证据"},
        995:   {"os": "service", "confidence": 0, "category": "service", "name": "POP3S", "note": "通用服务端口，仅作展示证据"},
        1433:  {"os": "service", "confidence": 0, "category": "service", "name": "MSSQL", "note": "通用服务端口，仅作展示证据"},
        1521:  {"os": "service", "confidence": 0, "category": "service", "name": "Oracle", "note": "通用服务端口，仅作展示证据"},
        2049:  {"os": "service", "confidence": 0, "category": "service", "name": "NFS", "note": "通用服务端口，仅作展示证据"},
        2375:  {"os": "service", "confidence": 0, "category": "service", "name": "Docker", "note": "通用服务端口，仅作展示证据"},
        3000:  {"os": "service", "confidence": 0, "category": "service", "name": "Node/Web", "note": "通用服务端口，仅作展示证据"},
        3306:  {"os": "service", "confidence": 0, "category": "service", "name": "MySQL", "note": "通用服务端口，仅作展示证据"},
        5000:  {"os": "service", "confidence": 0, "category": "service", "name": "UPnP/Web", "note": "通用服务端口，仅作展示证据"},
        5432:  {"os": "service", "confidence": 0, "category": "service", "name": "PostgreSQL", "note": "通用服务端口，仅作展示证据"},
        5985:  {"os": "service", "confidence": 0, "category": "service", "name": "WinRM", "note": "通用服务端口，仅作展示证据"},
        6379:  {"os": "service", "confidence": 0, "category": "service", "name": "Redis", "note": "通用服务端口，仅作展示证据"},
        8000:  {"os": "service", "confidence": 0, "category": "service", "name": "HTTP-alt", "note": "通用服务端口，仅作展示证据"},
        8080:  {"os": "service", "confidence": 0, "category": "service", "name": "HTTP-alt", "note": "通用服务端口，仅作展示证据"},
        8443:  {"os": "service", "confidence": 0, "category": "service", "name": "HTTPS-alt", "note": "通用服务端口，仅作展示证据"},
        8888:  {"os": "service", "confidence": 0, "category": "service", "name": "HTTP-alt", "note": "通用服务端口，仅作展示证据"},
        9000:  {"os": "service", "confidence": 0, "category": "service", "name": "HTTP-alt", "note": "通用服务端口，仅作展示证据"},
        9200:  {"os": "service", "confidence": 0, "category": "service", "name": "Elasticsearch", "note": "通用服务端口，仅作展示证据"},
        27017: {"os": "service", "confidence": 0, "category": "service", "name": "MongoDB", "note": "通用服务端口，仅作展示证据"},
        # === 多平台弱信号 ===
        22:    {"os": "unix_like", "confidence": 40, "category": "multi", "name": "SSH", "note": "SSH，多平台弱信号"},
    },
    # 单端口超时（秒）— 1秒够判定端口是否开放，不可达快速跳过
    "timeout": 1.0,
    # 并发扫描线程数
    "max_workers": 100,
}

# ============== TTL 探测配置 ==============
TTL_CONFIG = {
    # ping 包数量（1个包就够拿TTL，不需要2个）
    "count": 2,
    # 超时（秒）— 不可达设备等1秒就跳过
    "timeout": 1,
    # 重试次数（0=不重试，失败就失败，TTL只是辅助证据）
    "retries": 1,
    # 并发线程数（设备多可加到200）
    "max_workers": 100,
}

# ============== 电脑设备识别规则（按终端类型）==============
# 排除的终端类型（不视为电脑设备）
EXCLUDE_TERMINAL = ["phone", "other"]
# 目标终端类型（保留进入告警）
TARGET_TERMINAL = ["computer"]
# N/A 处理：终端类型未知时是否纳入检测
#   True  = 全部unknown进报告（数据量大，噪点多）
#   False = 默认排除unknown，但os_detector会对unknown做二次确认，
#           有电脑特征(MAC厂商是Intel/Dell等+TTL=128+hostname含PC关键词+端口开放)的升级为computer保留
#   推荐 False：精准优先，避免几千台手机/未知设备淹没有效告警
INCLUDE_UNKNOWN = False

# ============== 报告配置 ==============
REPORT_CONFIG = {
    # 报告格式
    "html": True,
    "csv": True,
    # 报告保留天数
    "retain_days": 30,
    # 风险等级判定
    "risk_levels": {
        "critical": {
            "label": "高危",
            "color": "#dc3545",
            "desc": "确认非法接入的电脑设备（Win/macOS），端口特征明显",
        },
        "high": {
            "label": "中高",
            "color": "#fd7e14",
            "desc": "非法接入且TTL/MAC判定为电脑设备，端口未开放",
        },
        "medium": {
            "label": "中",
            "color": "#ffc107",
            "desc": "非法接入，OS判定为N/A，需人工复核",
        },
        "low": {
            "label": "低",
            "color": "#28a745",
            "desc": "非法接入但判定为手机/网络设备，可忽略",
        },
    },
}

# ============== 邮件配置（可选）==============
SMTP_CONFIG = {
    "enabled": True,        # 是否启用邮件发送
    "host": _env_str("WLAN_SMTP_HOST", "smtp.example.com"),   # SMTP服务器
    "port": _env_int("WLAN_SMTP_PORT", 465),                # 端口（465=SSL, 587=STARTTLS）
    "use_ssl": True,
    "username": _env_str("WLAN_SMTP_USER", "noreply@example.com"),   # 发件邮箱
    "password": _env_str("WLAN_SMTP_PASSWORD", ""),         # 由环境注入，不再硬编码
    "from_addr": _env_str("WLAN_SMTP_FROM", "noreply@example.com"),  # 发件人地址
    "to_addrs": [x.strip() for x in _env_str(
        "WLAN_SMTP_TO", "").split(",") if x.strip()],  # 收件人列表
    "subject_prefix": "[无线设备审计]",  # 邮件主题前缀
}
# ============== 报告前端配置（可选）==============
# web_server.py 使用；建议仅绑定内网网卡，或用防火墙/安全组限制来源IP
WEB_CONFIG = {
    "enabled": True,
    "host": _env_str("WLAN_HOST", "0.0.0.0"),   # 容器内由 entrypoint 覆写为 0.0.0.0
    "port": _env_int("WLAN_PORT", 8899),
    "password": _env_str("WLAN_PASSWORD", ""),       # 由环境注入，不再硬编码
    "session_hours": 12,       # 会话有效期（小时）
    "max_login_failures": 5,   # 连续失败N次后锁定
    "run_cooldown_sec": 60,  
    "lockout_minutes": 15,     # 锁定时长（分钟）
}

# ============== 点位图（弱电图纸）配置 ==============
BLUEPRINT_CONFIG = {
    "enabled": True,
    "max_mb": 150,             # 单个图纸文件大小上限（MB），大PDF建议不超过此值
    "dir": "output/blueprints",  # 图纸存放目录（相对项目根）
}


# ============== 日志配置 ==============
LOG_CONFIG = {
    "level": "INFO",         # DEBUG/INFO/WARNING/ERROR
    "format": "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    "file_size_mb": 10,
    "backup_count": 7,
}
# ============== Aruba控制器黑名单配置 ==============
ARUBA_CONFIG = {
    "enabled": True,
    "block_host": _env_str("WLAN_ARUBA_BLOCK_HOST", ""),   # 拉黑/解除拉黑 使用的控制器
    "query_host": _env_str("WLAN_ARUBA_QUERY_HOST", ""),    # 黑名单查询 使用的控制器
    "username": _env_str("WLAN_ARUBA_USER", "admin"),                  # 管理员账号
    "password": _env_str("WLAN_ARUBA_PASSWORD", ""),                   # 由环境注入，不再硬编码
    "timeout": 10,                  # API超时（秒）
    "cache_hours": 24,              # 黑名单缓存有效期（小时），超时后访问自动重新同步
}
# ============== 运行模式 ==============
RUN_MODE = {
    # 是否启用TTL探测（Linux服务器需支持ping）
    "enable_ttl_detect": True,
    # 是否启用端口扫描（Linux服务器需能访问内网设备IP）
    "enable_port_scan": True,
    # 端口扫描并发上限（避免压力过大）
    "port_scan_batch_size": 100,
    # 探测失败的设备是否纳入报告
    "include_unreachable": True,
}
#######

COLLECT_CONFIG = {
    "enabled": True,
    "python": _env_str("WLAN_COLLECT_PYTHON", "/opt/aruba-monitor/venv/bin/python"),
    "script": _env_str("WLAN_COLLECT_SCRIPT", "/opt/aruba-monitor/aruba_user_monitor.py"),
    "args": ["--once"],
    "cwd": "",
    "timeout_sec": 300,
    "continue_on_fail": True,
}
