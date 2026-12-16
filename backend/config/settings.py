"""Django 配置。

与原项目的差异：
- 原项目 settings.py 500+ 行 + config.py 里明文库密码/支付密钥，且两者循环 import。
  这里全部走环境变量，settings 只保留一份，敏感信息不进仓库。
- 依赖做了减法：去掉 drf-yasg（已停更、不支持 OpenAPI3）、django-simple-captcha、
  pandas（只为读个 Excel）、channels（原项目里是注释状态）。
"""
import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env(key, default=None):
    value = os.getenv(key, default)
    return value


def env_bool(key, default=False):
    return str(os.getenv(key, str(default))).lower() in ("1", "true", "yes", "on")


def env_list(key, default=()):
    raw = os.getenv(key)
    return [item.strip() for item in raw.split(",") if item.strip()] if raw else list(default)


def _load_secret_key():
    """SECRET_KEY 缺失时的兜底：自动生成随机密钥并持久化到本地文件。

    绝不回退到写死的「开发默认值」——那个值在代码仓库里人人可见，
    拿到它就能伪造任意用户的 JWT（登录态完全失守）。
    生产环境应在 .env 里显式配置 SECRET_KEY；这里的兜底只保证服务能启动。
    """
    configured = env("SECRET_KEY", "").strip()
    if configured:
        return configured
    keyfile = BASE_DIR / ".secret_key"
    try:
        if keyfile.exists():
            existing = keyfile.read_text().strip()
            if existing:
                return existing
        import secrets as _secrets

        generated = _secrets.token_urlsafe(64)
        keyfile.write_text(generated)
        try:
            os.chmod(keyfile, 0o600)
        except OSError:
            logger.debug("忽略非关键异常", exc_info=True)
        return generated
    except OSError:
        logger.debug("忽略非关键异常", exc_info=True)
        import secrets as _secrets

        return _secrets.token_urlsafe(64)


SECRET_KEY = _load_secret_key()
# 生产必须显式设 DEBUG=false；未配置时按最严格处理（错误页不泄露堆栈与配置）
DEBUG = env_bool("DEBUG", False)
# Host 头攻击面收紧：默认只放行本机，生产通过 .env 的 ALLOWED_HOSTS 配置实际地址
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", ["localhost", "127.0.0.1"])
CORS_ALLOW_ALL_ORIGINS = env_bool("CORS_ALLOW_ALL", False)
# 同源部署时用不到跨域；本地开发前端(5173)默认放行
CORS_ALLOWED_ORIGINS = env_list("CORS_ORIGINS", ["http://localhost:5173", "http://127.0.0.1:5173"])

# ---------------- 应用 ----------------
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "corsheaders",
    "drf_spectacular",
    "core",
    "system",
]

# 插件自动发现：往 plugins/ 下放一个带 models.py 的目录即自动挂载，
# 不需要改 settings，也不需要改 urls。
# ad_user（AD 账号总表）已并入「账号管理」，默认禁用；需要时从 PLUGIN_DISABLED 里去掉即可。
PLUGIN_BLACKLIST = set(env_list("PLUGIN_DISABLED", ("ad_user",)))
_plugins_dir = BASE_DIR / "plugins"
for item in sorted(_plugins_dir.iterdir() if _plugins_dir.exists() else []):
    if item.is_dir() and (item / "models.py").exists() and item.name not in PLUGIN_BLACKLIST:
        INSTALLED_APPS.append(f"plugins.{item.name}")

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "core.middleware.OperationLogMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

# ---------------- 数据库 ----------------
if env("DB_ENGINE", "sqlite") == "mysql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": env("DB_NAME", "netops"),
            "USER": env("DB_USER", "root"),
            "PASSWORD": env("DB_PASSWORD", ""),
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "3306"),
            "CONN_MAX_AGE": int(env("DB_CONN_MAX_AGE", "60")),
            "OPTIONS": {"charset": "utf8mb4", "init_command": "SET sql_mode='STRICT_TRANS_TABLES'"},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {"timeout": 20},
        }
    }

# ---------------- 缓存 ----------------
if env("REDIS_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": env("REDIS_URL"),
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# ---------------- 认证 ----------------
AUTH_USER_MODEL = "system.User"
AUTH_PASSWORD_VALIDATORS = [
    # P3-6：与 core/passwords.py 的 8 位下限对齐（此前这里写 6，两套策略并存）。
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ("system.authentication.SingleTokenAuthentication",),
    "DEFAULT_PERMISSION_CLASSES": ("core.permissions.RBACPermission",),
    "DEFAULT_PAGINATION_CLASS": "core.pagination.ApiPagination",
    "PAGE_SIZE": 10,
    "EXCEPTION_HANDLER": "core.exceptions.custom_exception_handler",
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # 日期统一给前端字符串，避免时区/格式二次处理
    "DATETIME_FORMAT": "%Y-%m-%d %H:%M:%S",
    "UNAUTHENTICATED_USER": None,
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=int(env("TOKEN_HOURS", "8"))),
    # 登录续期：refresh 有效期 24 小时，搭配 ROTATE_REFRESH_TOKENS=True
    # （simplejwt 每次刷新都会给新 refresh 重设 iat/exp，即从「现在」重新计时）。
    # 效果：连续 24 小时内有任何实际操作就一直保持登录，连续 24 小时无操作才退出。
    "REFRESH_TOKEN_LIFETIME": timedelta(hours=int(env("REFRESH_HOURS", "24"))),
    "ROTATE_REFRESH_TOKENS": True,
    "AUTH_HEADER_TYPES": ("Bearer", "JWT"),  # 同时兼容老前端的 JWT 前缀
    "UPDATE_LAST_LOGIN": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": env("APP_TITLE", "NetOps 管理平台 API"),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# ---------------- 业务开关 ----------------
APP_TITLE = env("APP_TITLE", "NetOps 管理平台")
# 同一账号只允许一处在线：默认关闭（内部运维工具，多人共用账号轮流登录的场景更常见）
# 需要恢复时在 .env 里设 SINGLE_TOKEN=true 即可，新登录会挤掉旧登录
SINGLE_TOKEN = env_bool("SINGLE_TOKEN", False)
CAPTCHA_ENABLED = env_bool("CAPTCHA_ENABLED", True)
OPERATION_LOG_ENABLED = env_bool("OPERATION_LOG_ENABLED", True)
# ICMP 存活探测：每台设备发 PING_COUNT 个包，只要有 1 个应答就算在线。
# 单包容易因为无线漫游 / 瞬时拥塞误判离线，默认发 3 个包（每个等 2 秒）。
PING_TIMEOUT = int(env("PING_TIMEOUT", "2"))
PING_COUNT = int(env("PING_COUNT", "3"))

# 交换机/防火墙采集账号（port_search、config_backup 使用，留空则相关功能返回"未配置"）
NETMIKO_USERNAME = env("NETMIKO_USERNAME", "")
NETMIKO_PASSWORD = env("NETMIKO_PASSWORD", "")
SWITCH_DEVICE_TYPE = env("SWITCH_DEVICE_TYPE", "huawei")
SWITCH_OS = env("SWITCH_OS", "huawei")
# 配置备份 SSH 超时（秒）：连接/认证/握手默认 90s（慢设备握手时间较长，
# 此前为 netmiko 默认 10~15s → 20s → 45s），抓取配置读取默认 180s。
# 单个目标可在 backup-target-profiles.json 里覆盖，上限见 storage.py。
CONFIG_BACKUP_TIMEOUT = int(env("CONFIG_BACKUP_TIMEOUT", "90") or 90)
CONFIG_BACKUP_READ_TIMEOUT = int(env("CONFIG_BACKUP_READ_TIMEOUT", "180") or 180)
# 批量配置备份并发数（同时 SSH 的设备台数）。32 并发下 187 台约 6 轮即可跑完；
# 设备会话压力大时可调到 16，想更快可调到 48/64（上限 64）。
CONFIG_BACKUP_WORKERS = int(env("CONFIG_BACKUP_WORKERS", "32") or 32)

# AD / LDAP 同步（aduser_mgt 账号管理、aduser_create 账号创建、haiwai 海外开通、supplier 供应商）
LDAP_SERVER = env("LDAP_SERVER", "")
LDAP_BASE_DN = env("LDAP_BASE_DN", "")
LDAP_BIND_DN = env("LDAP_BIND_DN", "")
LDAP_BIND_PASSWORD = env("LDAP_BIND_PASSWORD", "")
LDAP_DOMAIN = env("LDAP_DOMAIN", "")
# 域控密码策略：与域上 maxPwdAge 保持一致（单位：天）
AD_PASSWORD_MAX_AGE_DAYS = int(env("AD_PASSWORD_MAX_AGE_DAYS", "180"))
# 供应商 OU（账号管理检索 + 账号创建的目标 OU），示例：OU=Suppliers,DC=example,DC=com
AD_SUPPLIER_OU = env("AD_SUPPLIER_OU", "")
# 账号管理模块检索的 OU（内部员工），重置密码等操作都基于这个范围
AD_ACCOUNT_OU = env("AD_ACCOUNT_OU", "")
# 海外 VPN 组 DN（海外开通时把账号加入该组），示例：CN=VPN_Users,OU=Groups,DC=example,DC=com
AD_OVERSEAS_VPN_GROUP = env("AD_OVERSEAS_VPN_GROUP", "")
# 海外账号所在 OU，示例：OU=Overseas,OU=Suppliers,DC=example,DC=com
AD_OVERSEAS_OU = env("AD_OVERSEAS_OU", "")
# 识别为「海外 VPN」安全组的名称关键字（按实际组名配置，默认 VPN）
AD_OVERSEAS_GROUP_KEYWORD = env("AD_OVERSEAS_GROUP_KEYWORD", "vpn")

# aTrust 目录同步（海外开通 / 账号创建后触发权限下发）
ATRUST_IPS = env_list("ATRUST_IPS", [])
ATRUST_USER = env("ATRUST_USER", "UserSync")
ATRUST_PASSWORD = env("ATRUST_PASSWORD", "")
ATRUST_USER_DIRECTORY_ID = env("ATRUST_USER_DIRECTORY_ID", "")
ATRUST_LOGIN_MODE = env("ATRUST_LOGIN_MODE", "auto")
# Selenium Remote 地址（独立 chrome 容器，如 http://chrome:4444/wd/hub）；留空走本机 chromedriver
ATRUST_SELENIUM_URL = env("ATRUST_SELENIUM_URL", "")

PORT_SEARCH_SWITCH = env("PORT_SEARCH_SWITCH", "")
# 端口搜索：SNMP 团体字 + 网关后缀（IP 前两段 + 后缀 = 网关地址）。
# 团体字不设代码默认值——硬编码在仓库里的凭据等于公开，未配置时相关功能明确报错
SNMP_COMMUNITY = env("SNMP_COMMUNITY", "")
PORT_GATEWAY_SUFFIX = env("PORT_GATEWAY_SUFFIX", ".6.1")
# SNMP 采集间隔默认值（分钟）：页面「巡检与采集设置」保存后以 Redis 里的值为准，
# 这里只是首次/未配置时的兜底
SNMP_INTERVAL_MINUTES = int(env("SNMP_INTERVAL_MINUTES", "5") or 5)

# ---------------- 异构系统整合 ----------------
# 网络设备统一视图（原 net-user-dashboard，FastAPI）
NETVIEW_BASE_URL = env("NETVIEW_BASE_URL", "http://netview:8000")
NETVIEW_USERNAME = env("NETVIEW_USERNAME", "admin")
NETVIEW_PASSWORD = env("NETVIEW_PASSWORD", "")
# 无线审计（原 wireless_device_audit，读它的输出目录做页面聚合）
WLAN_BASE_URL = env("WLAN_BASE_URL", "http://wlanaudit:8899")
WLAN_OUTPUT_DIR = env("WLAN_OUTPUT_DIR", str(BASE_DIR / "wlanaudit_output"))
# 审计服务的 Web 登录口令（拉黑/加白等处置动作需要先登录它）
WLAN_PASSWORD = env("WLAN_PASSWORD", "")

# ---------------- Celery ----------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", "redis://127.0.0.1:6379/1")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/2")
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_EAGER", True)  # 没有 broker 时也能本地跑
CELERY_TASK_SERIALIZER = "json"
CELERY_TIMEZONE = "Asia/Shanghai"
# 单个任务的时间上限。worker 只有 2 个槽，一个卡死的 SSH/SNMP 任务会永久占住
# 其中一个，之后所有定时任务只能排队，逐渐全部静默跳过。
# 软超时先抛 SoftTimeLimitExceeded，任务自己的 finally（释放 Redis 锁）能跑到；
# 硬超时兜底 SIGKILL 杀进程，槽位一定会回来。
# 批量备份这类天然耗时长的任务在装饰器上单独放宽。
CELERY_TASK_SOFT_TIME_LIMIT = 900       # 15 分钟
CELERY_TASK_TIME_LIMIT = 1200           # 20 分钟

# ---- 投递可靠性（P1-10 代码侧）----
# 默认 acks_late=False：worker 一拿到消息就 ACK。进程被 SIGKILL / OOM / 上一节的
# 硬超时杀掉时，消息已经不在队列里，这个任务永久丢失 —— 而 worker 恰好是
# `restart: always` + 20 分钟硬超时，容器重启一次就静默丢一批任务。
# 改成「执行完才 ACK」+「worker 丢了就重投」；代价是任务可能重复执行一次，
# 所以下面各任务都按幂等写（upsert / 覆盖写），并有选择地加了 autoretry。
CELERY_TASK_ACKS_LATE = env_bool("CELERY_ACKS_LATE", True)
# prefetch=1：worker 只有 2 个并发槽，默认预取 4 倍会让慢任务把消息积压在
# worker 本地内存而不是队列里（重启即丢，且不好观察），也让 acks_late 的重投
# 粒度变粗。
CELERY_WORKER_PREFETCH_MULTIPLIER = int(env("CELERY_PREFETCH_MULTIPLIER", "1"))
# worker 进程"消失"（被杀，而不是抛异常）时把消息还给 broker，配合 acks_late 生效
CELERY_TASK_REJECT_ON_WORKER_LOST = env_bool("CELERY_REJECT_ON_WORKER_LOST", True)
# broker（redis）比 worker 晚就绪时不要直接退出，否则 restart: always 会反复重启
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = env_bool("CELERY_BROKER_RETRY_ON_STARTUP", True)

# ---- 日志（与上面的 LOGGING 配合，worker 侧关键）----
# `celery -A config worker -l info` 默认 worker_hijack_root_logger=True：worker
# 启动时会把 logging.root 的 handlers 整个换成它自己的 console handler，
# Django 配在 root 上的 file handler 会被丢掉 —— 于是 backend 的日志能落盘、
# worker 的日志只进 docker logs，两边行为不一致。这里关掉劫持，让 settings.LOGGING
# 对两个容器统一生效（celery 自己的日志走已显式配置的 "celery" logger）。
CELERY_WORKER_HIJACK_ROOT_LOGGER = env_bool("CELERY_HIJACK_ROOT_LOGGER", False)
# worker 里 print() 的内容改为进日志（默认 WARNING 太窄，调度信息会丢）
CELERY_WORKER_REDIRECT_STDOUTS = env_bool("CELERY_REDIRECT_STDOUTS", True)
CELERY_WORKER_REDIRECT_STDOUTS_LEVEL = env("CELERY_REDIRECT_STDOUTS_LEVEL", "INFO")

# 定时调度（worker 需带 -B 参数启动内嵌 beat）
from celery.schedules import crontab  # noqa: E402

import logging
logger = logging.getLogger(__name__)

CELERY_BEAT_SCHEDULE = {
    # AD 账号同步：每 3 小时的 50 分拉一次（0/3/6/9/12/15/18/21 点）。
    # 「密码剩余天数」是同步那一刻算出来存库的，不是发信时实时算的；
    # 16:00 发提醒时用的是 15:50 那一轮的数据，只差 10 分钟，跨整天刻度不会差 1 天。
    # 想更新鲜就把 hour 去掉，改成每小时 50 分。
    "sync-ad-accounts-3h": {
        "task": "plugins.aduser_mgt.tasks.sync_ad_accounts",
        "schedule": crontab(minute=50, hour="*/3"),
    },
    # 供应商 OU / VPN 组：每周一 03:10 自动同步一次。
    # 域控新增/改名供应商后，建号页的供应商下拉和 VPN 组要等一次同步才选得到，
    # 以前只能有人想起来去点「从域控同步」。想改成半个月一次就用
    # crontab(minute=10, hour=3, day_of_month="1,16")。
    "supplier-sync-weekly": {
        "task": "plugins.supplier.tasks.sync_suppliers",
        "schedule": crontab(minute=10, hour=3, day_of_week="mon"),
    },
    # 设备自动探测滴答：每分钟检查一次配置（开关/间隔存 Redis，页面可改），
    # 到期才真正执行 ICMP 巡检
    "probe-tick": {
        "task": "plugins.device_check.tasks.probe_tick",
        "schedule": crontab(minute="*"),
    },
    # SNMP 采集滴答：每分钟检查一次配置（间隔存 Redis，页面可改，默认 5 分钟），
    # 到期才真正执行采集
    "snmp-tick": {
        "task": "plugins.device_monitor.tasks.snmp_tick",
        "schedule": crontab(minute="*"),
    },
    # SNMP 无数据复检：每分钟滴答，对首次采不到数据的设备 1 分钟后复检，
    # 连续 3 次（首次 + 2 次复检）都拿不到数据才真正告警
    "snmp-confirm-tick": {
        "task": "plugins.device_monitor.tasks.snmp_confirm_tick",
        "schedule": crontab(minute="*"),
    },
    # 配置备份滴答：每分钟检查一次页面配置的定时备份（默认关闭）
    "config-backup-tick": {
        "task": "plugins.config_backup.tasks.config_backup_tick",
        "schedule": crontab(minute="*"),
    },
    # 告警后跟踪探测：每分钟滴答，对已发出离线告警的设备按页面配置的间隔
    # （默认 2 分钟）单独 ping，一旦恢复立即发恢复通知，不等下一轮巡检
    "alert-watch": {
        "task": "plugins.alerts.tasks.alert_watch_tick",
        "schedule": crontab(minute="*"),
    },
    # 告警对账：每 5 分钟按设备当前状态把漏掉恢复钩子的告警自动闭环
    "alert-reconcile": {
        "task": "plugins.alerts.tasks.reconcile_alerts",
        "schedule": crontab(minute="*/5"),
    },
    # AD 密码到期邮件提醒：每分钟检查一次页面配置的发送时间（默认关闭），
    # 到点且当天没发过才真正发，改时间/档位不需要重启
    "ad-mail-tick": {
        "task": "plugins.aduser_mgt.tasks.ad_mail_tick",
        "schedule": crontab(minute="*"),
    },
}

# ---------------- 静态与日志 ----------------
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = False  # 与原项目一致：库里存本地时间，避免迁移旧数据时全量时区换算

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024

# ---------------- 内网设备 TLS ----------------
# 采集目标（aTrust / AC / Aruba）都是自签证书。默认仍然关闭校验，与历史行为
# 完全一致；等内网 CA 就绪后设 INSECURE_TLS=0（可选 INSECURE_TLS_CA 指定 CA
# 路径）即可开启完整校验，无需改代码。见 core/tls.py。
INSECURE_TLS = env_bool("INSECURE_TLS", True)
INSECURE_TLS_CA = env("INSECURE_TLS_CA", "")

# ---------------- AD 密码到期提醒的默认链接 ----------------
# 这些链接原本硬编码在 models.py 的字段 default 与 mailer.py 的兜底里，属于
# "把环境信息写进代码"。现在改为：字段默认空，页面配置优先，未配置时回落到
# 下面三个（由 .env 提供，不配则为空字符串，邮件里对应链接就不显示）。
AD_MAIL_PORTAL_URL = env("AD_MAIL_PORTAL_URL", "")
AD_MAIL_BACKUP_URL = env("AD_MAIL_BACKUP_URL", "")
AD_MAIL_GUIDE_URL = env("AD_MAIL_GUIDE_URL", "")

# 日志目录与文件名可用环境变量覆盖，让 backend 与 worker 落在同一个宿主
# 目录但不同文件（两个容器各写各的 RotatingFileHandler，共用一个文件会互相
# 轮转截断；共用目录是为了排障时一起翻）：
#   backend: 默认 /app/logs/app.log     （compose 已挂 ./data/logs:/app/logs）
#   worker : LOG_FILE=worker.log        （需在 compose 的 worker 服务加同一条挂载）
# 也兼容只给 LOG_DIR 的场景（例如侧车容器改挂到 /var/log/netops）。
LOG_DIR = Path(env("LOG_DIR", str(BASE_DIR / "logs")))
LOG_FILE = env("LOG_FILE", "app.log")
LOG_PATH = LOG_DIR / LOG_FILE
LOG_DIR.mkdir(parents=True, exist_ok=True)

# ---------------- 日志 ----------------
# 原实现只有一个 "netops" logger 写文件，django / celery / 第三方库的日志全部
# 只进 stdout（= docker logs，无轮转、容器删了就没了）。app.log 因此长期不更新，
# 出问题时翻不到 traceback —— 线上 app.log 里那条 DataError 是 netops logger
# 顺带记到的，django.db.backends 自己的告警反而没落盘。
#
# 这里改成：root 统一带 file handler，再为关键命名空间显式声明，保证
#   - 所有 logger（含第三方）默认落盘；
#   - django.request 的 4xx/5xx、celery 的 worker 异常、gunicorn 的启动错误都留下；
#   - 用 propagate=False 避免同一条日志被 file handler 重复写多份。
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "std": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "std",
        },
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": LOG_PATH,
            # 20MB x 5：10MB 在高频告警时会一天滚完，翻不到历史
            "maxBytes": 20 * 1024 * 1024,
            "backupCount": 5,
            "formatter": "std",
            "encoding": "utf-8",
            # delay：gunicorn 多 worker / --preload 时避免每个进程在 import 期
            # 就打开同一个文件句柄
            "delay": True,
        },
    },
    "root": {"handlers": ["console", "file"], "level": "INFO"},
    "loggers": {
        "netops": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "django": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "django.request": {"handlers": ["console", "file"], "level": "WARNING", "propagate": False},
        "django.db.backends": {"handlers": ["console", "file"], "level": "WARNING", "propagate": False},
        "django.security": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "celery": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "gunicorn.error": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "gunicorn.access": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        # urllib3 每次关校验都会刷 InsecureRequestWarning，保留但不进文件，避免淹没业务日志
        "urllib3": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
