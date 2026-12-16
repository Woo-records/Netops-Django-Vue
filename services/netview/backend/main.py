"""FastAPI 入口。

职责:
- 注册 API 路由
- 启动时初始化数据库 + 后台调度器
- 静态文件服务前端
"""
import logging
import os
import sys

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .database import db_session
from .models import User
from .routers.auth import get_current_user
from .scheduler import start_scheduler, stop_scheduler, init_db, collect_once, get_collect_status
from .routers import auth, overview, systems, users, network, oplogs


def _setup_logging():
    """统一日志出口：默认 INFO 打到 stdout，同时可落 LOG_DIR/app.log。

    修复前 root logger 是 WARNING 且没有 handler，logger.info() 全部被丢弃，
    排查采集问题时看不到任何运行轨迹。
    """
    level_name = (os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    level = getattr(logging, level_name, logging.INFO)
    # 默认只打 stdout，由 docker 的 json-file 轮转（50m×3）兜底；
    # 只有显式设置 LOG_DIR 时才额外落文件，且必须带轮转，避免撑爆容器层。
    handlers = [logging.StreamHandler(sys.stdout)]
    log_dir = (os.getenv("LOG_DIR") or "").strip()
    if log_dir:
        try:
            from logging.handlers import RotatingFileHandler

            os.makedirs(log_dir, exist_ok=True)
            handlers.append(RotatingFileHandler(
                os.path.join(log_dir, "netview.log"),
                maxBytes=20 * 1024 * 1024, backupCount=3, encoding="utf-8",
            ))
        except OSError as exc:  # 日志文件不可用不阻断服务启动
            print("netview: 日志文件不可写，退化为只打 stdout: %s" % exc, file=sys.stderr)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        handlers=handlers,
        force=True,
    )
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


_setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动
    init_db()
    start_scheduler()
    yield
    # 关闭
    stop_scheduler()


# 生产环境（ENV=prod/production）关闭 OpenAPI 文档，避免接口清单与 schema 外泄
_IS_PROD = (settings.ENV or "").strip().lower() in ("prod", "production")


def _cors_origins() -> list:
    """CORS 白名单。默认只放行本机调试来源，任何情况下都不返回 "*"。"""
    raw = (getattr(settings, "CORS_ORIGINS", "") or "").strip()
    if raw:
        return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    return [
        "http://localhost", "http://localhost:8000", "http://localhost:5173",
        "http://127.0.0.1", "http://127.0.0.1:8000", "http://127.0.0.1:5173",
    ]


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
    # 生产环境 /docs /redoc /openapi.json 一律 404
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
)

# CORS：显式白名单 + 显式方法/头部，不再使用 "*"
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def no_cache_middleware(request: Request, call_next):
    """缓存策略：只对 HTML 禁缓存；/assets/** 静态资源允许短缓存 + 复验。"""
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/assets/"):
        # 前端资源文件名不带内容哈希，取 5 分钟 + must-revalidate 折中：
        # 既避免每个请求都整包重下，又能让发版最多 5 分钟内生效。
        response.headers.setdefault(
            "Cache-Control", "public, max-age=300, must-revalidate"
        )
        return response
    ctype = (response.headers.get("content-type") or "").lower()
    if path == "/" or "text/html" in ctype:
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


# API 路由
app.include_router(auth.router)
app.include_router(overview.router)
app.include_router(systems.router)
app.include_router(users.router)
app.include_router(network.router)
app.include_router(oplogs.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "version": settings.APP_VERSION}


@app.post("/api/collect/now")
def trigger_collect_now(request: Request, current: User = Depends(get_current_user)):
    """立即触发一次采集（记操作日志）。需要登录，未携带有效凭证返回 401。

    不排队：若定时轮次或上一次手动采集还在跑，直接返回提示，
    避免两轮并发把正在运行的浏览器杀掉（历史失败原因之一）。
    """
    from .routers.audit import log_operation, client_ip_of

    # 审计归属取真实登录用户，不再硬编码 admin
    username = current.username

    def _audit():
        with db_session() as sess:
            log_operation(sess, username, "collect", target="全部系统",
                          detail="手动触发立即采集", client_ip=client_ip_of(request))

    started = collect_once(blocking=False, on_start=_audit)
    if not started:
        return {"ok": False, "message": "已有采集任务正在运行，请稍后再试"}
    return {"ok": True, "message": "采集已触发"}


@app.get("/api/collect/status")
def collect_status(current: User = Depends(get_current_user)):
    """返回采集调度状态（下次采集时间/间隔/是否上班时段），供前端倒计时。需要登录。"""
    return get_collect_status()


# 静态前端
FRONTEND_DIR = (Path(__file__).resolve().parent.parent / "frontend").resolve()
if FRONTEND_DIR.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


def _resolve_frontend_file(rel_path: str):
    """把 URL 路径安全解析成 FRONTEND_DIR 下的文件；非法/越界返回 None。

    防护要点（对应审计 P0-1 路径穿越）：
    1. 拒绝含 ".." 的路径（Starlette 已对 %2e%2e 等百分号编码解码，这里看到的是明文）；
    2. resolve() 之后再校验结果仍在 FRONTEND_DIR 之下，顺带挡掉符号链接逃逸。
    """
    if not rel_path:
        return None
    if ".." in rel_path or rel_path.startswith(("/", "\\")):
        return None
    try:
        candidate = (FRONTEND_DIR / rel_path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if candidate != FRONTEND_DIR and FRONTEND_DIR not in candidate.parents:
        return None
    return candidate


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


# 这些路径由框架占用（OpenAPI 文档/schema）；生产环境必须显式 404，
# 否则会被下面的 SPA fallback 当成普通前端路由、以 200 返回首页。
_RESERVED_PATHS = ("docs", "redoc", "openapi.json", "openapi.yaml",
                   "docs/oauth2-redirect", "redoc.html")


@app.get("/{path:path}")
def spa_fallback(path: str):
    """SPA 路由 fallback：只返回 FRONTEND_DIR 内的真实文件，其余一律回 index.html。"""
    # 未注册的 /api/* 应返回 JSON 404，而不是把 HTML 首页当成 200 返回
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not Found")
    # 已关闭的文档端点同样 404（ENV=dev 时这些路由由 FastAPI 自己注册，不会走到这里）
    if path in _RESERVED_PATHS:
        raise HTTPException(status_code=404, detail="Not Found")
    # 已被 mount 的 /assets 优先匹配,这里只兜底其它前端路径
    candidate = _resolve_frontend_file(path)
    if candidate is not None and candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(FRONTEND_DIR / "index.html")
