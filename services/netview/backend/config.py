"""全局配置。

所有可调参数从环境变量读取，方便容器化部署。
真实系统接入时只需要修改 .env 即可，不需要改代码。
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # 配置优先级：进程环境变量 > .env 文件。容器里只走环境变量
    # （镜像内已不含 .env，见 services/netview/.dockerignore）；.env 仅用于本机开发。
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 应用基础
    APP_NAME: str = "Net User Dashboard"
    APP_VERSION: str = "0.1.0"
    ENV: str = "prod"  # prod / dev
    SECRET_KEY: str = "change-me-in-prod-please-use-a-long-random-string"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 720  # 12 小时

    # CORS 允许来源（逗号分隔，如 https://netops.example.com,http://localhost:5173）。
    # 留空 = 只放行本机调试来源（http://localhost / http://127.0.0.1），绝不放开 "*"。
    # 同源部署（前端由本服务自己托管）时无需配置。
    CORS_ORIGINS: str = ""

    # 数据库（MySQL，直连公司现有 MySQL 实例 mysql）
    # 如指定 DB_URL 则直接使用；否则按下面五项拼 MySQL URL
    DB_URL: str | None = None
    DB_HOST: str = "mysql"
    DB_PORT: int = 3306
    DB_USER: str = ""
    DB_PASSWORD: str = ""
    DB_NAME: str = "nud"

    # Aruba 无线原始数据源（读公司现有 MySQL，表 aruba_global_users）
    ARUBA_DB_HOST: str = "mysql"
    ARUBA_DB_PORT: int = 3306
    ARUBA_DB_USER: str = ""
    ARUBA_DB_PASSWORD: str = ""
    ARUBA_DB_NAME: str = "sys"          # Aruba 数据所在库
    ARUBA_DB_TABLE: str = "aruba_global_users"

    # AD 域（用于反查中文姓名 displayName）
    AD_SERVER: str = ""  # 例如 ldaps://dc.example.com
    AD_BASE_DN: str = ""  # 例如 DC=example,DC=com
    AD_BIND_DN: str = ""
    AD_BIND_PASSWORD: str = ""
    AD_USE_SSL: bool = True
    AD_TIMEOUT: int = 20

    # 鉴权默认账号（首次启动时自动创建）
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str = ""

    # 采集调度
    COLLECT_INTERVAL_SECONDS: int = 300  # 5 分钟（工作日上班时间的采集间隔）
    COLLECT_TIMEOUT_SECONDS: int = 30

    # 单轮采集的最大并发系统数（AC/aTrust 走 Selenium，每并发一套 Chrome，过大会打满 CPU）
    COLLECT_MAX_WORKERS: int = 4
    # 上一轮采集结束后至少空闲多少秒再开始下一轮（给浏览器进程退出留时间）
    COLLECT_MIN_GAP_SECONDS: int = 30
    # 非工作时间（下班/周末）的采集间隔，降低频率省资源
    OFF_HOURS_INTERVAL_SECONDS: int = 3600  # 1 小时
    # 上班时间段（周一到周五，此区间内用正常间隔）
    WORKDAY_START_HOUR: int = 9
    WORKDAY_END_HOUR: int = 18
    WORKDAY_END_MINUTE: int = 30

    # 历史数据保留天数（超过则定期清理 raw_sessions / collection_logs）
    DATA_RETENTION_DAYS: int = 5

    # 是否启用真实采集器（False 时全部走 mock 数据）
    USE_REAL_COLLECTORS: bool = False

    # 深信服 AC 全局默认凭据（所有 AC 通用；System 表里按台配置可覆盖）
    AC_BASE_URL: str = ""   # 如 https://ac.example.com:11443
    AC_USER: str = ""
    AC_PASSWORD: str = ""

    def require_db_credentials(self) -> None:
        """DB 账号/口令必须由环境变量注入；为空时快速失败，避免用空口令连库。"""
        missing = [n for n in ("DB_USER", "DB_PASSWORD") if not getattr(self, n)]
        if missing:
            raise RuntimeError(
                "数据库凭据缺失: " + ", ".join(missing)
                + "（通过环境变量注入，参考 backend/.env.example）"
            )

    @property
    def database_url(self) -> str:
        if self.DB_URL:
            return self.DB_URL
        # 用 SQLAlchemy URL.create 处理密码里的特殊字符（如 #）
        from sqlalchemy.engine import URL
        return URL.create(
            "mysql+pymysql",
            username=self.DB_USER,
            password=self.DB_PASSWORD,
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=self.DB_NAME,
            query={"charset": "utf8mb4"},
        ).render_as_string(hide_password=False)


settings = Settings()
