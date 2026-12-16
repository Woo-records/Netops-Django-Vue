"""数据库连接与 Session 管理。"""
from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, Session, declarative_base
from sqlalchemy.pool import StaticPool

from .config import settings


def _ensure_mysql_database():
    """MySQL 下确保目标库存在（连接默认库，再 CREATE DATABASE IF NOT EXISTS）。"""
    url = settings.database_url
    if not url.startswith("mysql"):
        return
    try:
        import pymysql
        # 先直接连目标库：能连上说明库已存在，无需 DDL 权限（生产账号已收回 CREATE）
        try:
            probe = pymysql.connect(
                host=settings.DB_HOST, port=settings.DB_PORT,
                user=settings.DB_USER, password=settings.DB_PASSWORD,
                database=settings.DB_NAME, charset="utf8mb4", connect_timeout=8,
            )
            probe.close()
            return
        except Exception as exc:  # 库不存在或无权访问，才需要尝试建库
            print(f"[database] target db not directly reachable: {exc}")
        # 直接用 config 字段连接（避免 URL 里密码特殊字符被解析破坏）
        conn = pymysql.connect(
            host=settings.DB_HOST, port=settings.DB_PORT,
            user=settings.DB_USER, password=settings.DB_PASSWORD,
            charset="utf8mb4", connect_timeout=8,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{settings.DB_NAME}` "
                    f"DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci"
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as ex:
        # 建库失败不致命，通常意味着已存在或权限问题，交给后续连接报错
        print(f"[database] ensure database warning: {ex}")


def _build_engine():
    url = settings.database_url
    _ensure_mysql_database()
    kwargs = dict(pool_pre_ping=True, echo=(settings.ENV == "dev"))
    if url.startswith("sqlite"):
        # SQLite 单文件 + 多线程(调度器 + HTTP 同时访问)需要:
        #   StaticPool  单连接(避免连接数爆炸)
        #   check_same_thread=False  允许跨线程使用
        #   timeout=30  busy_timeout 等锁不立即报错
        #   WAL pragma  读写不互斥(写写仍串行,但读不会被写阻塞)
        kwargs.update(
            connect_args={"check_same_thread": False, "timeout": 30},
            poolclass=StaticPool,
        )
        eng = create_engine(url, **kwargs)

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_conn, _conn_record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()
        return eng
    else:
        # MySQL：连接池 + utf8mb4
        kwargs.update(
            pool_size=5, max_overflow=10, pool_recycle=3600,
            connect_args={"charset": "utf8mb4"},
        )
        return create_engine(url, **kwargs)


engine = _build_engine()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖注入用。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def db_session() -> Generator[Session, None, None]:
    """非 HTTP 上下文（如定时任务）使用。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
