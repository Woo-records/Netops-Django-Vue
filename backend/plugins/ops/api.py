"""服务器监控（仅本机，轻量实现）。

原项目用一张表登记多台服务器 + 一个 utils/server 包（上千行）采集各类指标，
实际最常用的只有 CPU / 内存 / 磁盘 / 负载。这里用 psutil 一个函数给全。
容器运行状况经宿主机 docker.sock 只读查询（compose 里挂载 :ro）。
"""
import http.client
import json
import logging
import os
import re
import platform
import shutil
import socket
import time

from django.conf import settings
from django.core.cache import cache
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from core.exceptions import BizError
from core.permissions import IsSuperUser, RBACPermission, is_superadmin
from core.response import ok

logger = logging.getLogger(__name__)

try:
    import psutil
except ImportError:  # 未安装时退化为基础信息，不影响系统启动
    psutil = None


class ServerInfoView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]
    permission_scope = "authenticated"

    @extend_schema(summary="本机资源概况", responses={200: dict})
    def get(self, request):
        total, used, free = shutil.disk_usage("/")
        payload = {
            "hostname": platform.node(),
            "platform": f"{platform.system()} {platform.release()}",
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "boot_time": None,
            "cpu_percent": None,
            "memory": {"total": total, "used": used, "free": free},
            "disk": {"total": total, "used": used, "free": free},
            "load": None,
            "psutil": bool(psutil),
        }
        if psutil:
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            load = os.getloadavg() if hasattr(os, "getloadavg") else None
            payload.update({
                "boot_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(psutil.boot_time())),
                "cpu_percent": psutil.cpu_percent(interval=0.3),
                "memory": {
                    "total": memory.total,
                    "used": memory.used,
                    "free": memory.available,
                    "percent": memory.percent,
                },
                "disk": {
                    "total": disk.total,
                    "used": disk.used,
                    "free": disk.free,
                    "percent": disk.percent,
                },
                "load": load,
            })
        return ok(payload)


class HealthView(APIView):
    authentication_classes = []
    permission_classes = []

    @extend_schema(summary="健康检查", responses={200: dict})
    def get(self, request):
        from django.db import connection

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            db_ok = True
        except Exception:  # noqa: BLE001
            db_ok = False
        # P3-11：匿名可访问的探活接口不暴露服务名与数据库状态，只回一个最小存活信号。
        # 容器 healthcheck 只判 HTTP 200，运维排查改看 /api/health/?verbose=1（需登录）。
        if request.query_params.get("verbose") in ("1", "true", "yes") and \
                getattr(request.user, "is_authenticated", False):
            return ok({"service": settings.APP_TITLE, "database": db_ok,
                       "status": "up" if db_ok else "degraded"})
        return ok({"status": "up" if db_ok else "degraded"})


class UnixHTTPConnection(http.client.HTTPConnection):
    """http.client 默认不支持 unix socket，重写 connect 即可复用其余逻辑。"""

    def __init__(self, socket_path, timeout=5):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


# 容器列表 15s 缓存：首页每次进都会请求，避免每次都打 docker API
_container_cache = {"ts": 0.0, "data": None}


class ContainersView(APIView):
    """容器运行状况（登录后可见；docker.sock 挂载缺失时返回 available=False）。"""

    permission_classes = [IsAuthenticated, RBACPermission]
    permission_scope = "authenticated"

    @extend_schema(summary="容器运行状况", responses={200: dict})
    def get(self, request):
        is_super = is_superadmin(request.user)
        if _container_cache["data"] is not None and \
                time.time() - _container_cache["ts"] < 15:
            data = dict(_container_cache["data"])
            # can_restart 因人而异，不能跟着缓存走
            data["can_restart"] = is_super
            return ok(data)

        data = {"available": False, "healthy": False, "items": [],
                "can_restart": is_superadmin(request.user)}
        sock_path = getattr(settings, "DOCKER_SOCKET_PATH", "/var/run/docker.sock")
        if os.path.exists(sock_path):
            try:
                conn = UnixHTTPConnection(sock_path)
                try:
                    conn.request("GET", "/v1.24/containers/json?all=1")
                    resp = conn.getresponse()
                    raw = json.loads(resp.read() or b"[]")
                finally:
                    conn.close()
                items = []
                for c in raw:
                    items.append({
                        "name": ((c.get("Names") or [""])[0] or "").lstrip("/"),
                        "image": c.get("Image", ""),
                        "state": c.get("State", ""),      # running / exited / paused...
                        "status": c.get("Status", ""),    # Up 3 days (healthy) 等
                    })
                items.sort(key=lambda x: x["name"])
                data = {
                    "available": bool(items),
                    "healthy": bool(items) and all(i["state"] == "running" for i in items),
                    # 超管才允许前端出现"重启"入口（后端接口同样双重校验）
                    "can_restart": is_superadmin(request.user),
                    "items": items,
                }
            except Exception as exc:  # noqa: BLE001
                data = {"available": False, "healthy": False,
                        "items": [], "error": str(exc)[:200]}

        _container_cache["ts"] = time.time()
        _container_cache["data"] = data
        return ok(data)


# 安全约束：只允许重启本平台自己的容器（按容器名前缀白名单），
# 其他业务容器（如 chrome、netview 等）一律拒绝，防止误操作越权。
RESTARTABLE_PREFIX = "netops-"
RESTART_COOLDOWN = 60  # 同一容器两次重启的最小间隔（秒），防止连点反复重启
# Docker 官方约束的容器名字符集（防 URL 段注入 / query 注入，正则白名单一票否决）
CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")


class ContainerRestartView(APIView):
    """重启异常容器。

    安全设计（多层防御）：
    1. 仅超级管理员（is_superuser 或 RBAC 超管角色）可调用；
    2. 容器名白名单：仅 netops-* 前缀，且拒绝路径分隔符等注入字符；
    3. 只提供 restart 动作，不暴露 stop / rm / exec 等高危操作；
    4. 冷却期：同一容器 60s 内只允许重启一次；
    5. 全量审计：写操作日志（操作人 / 容器名 / 来源 IP / 结果）。
    """

    permission_classes = [IsAuthenticated, RBACPermission, IsSuperUser]

    @extend_schema(summary="重启容器", request=None, responses={200: dict})
    def post(self, request):
        name = str(request.data.get("name") or "").strip()
        if (not name or not name.startswith(RESTARTABLE_PREFIX)
                or not CONTAINER_NAME_RE.match(name)):
            raise BizError(f"容器「{name or '(空)'}」不在重启白名单内（仅支持 {RESTARTABLE_PREFIX}*）")

        cooldown_key = f"container:restart:{name}"
        if cache.get(cooldown_key):
            raise BizError(f"「{name}」刚执行过重启（{RESTART_COOLDOWN}s 冷却期），请稍候再试")

        sock_path = getattr(settings, "DOCKER_SOCKET_PATH", "/var/run/docker.sock")
        if not os.path.exists(sock_path):
            raise BizError("docker.sock 不可用，无法执行重启")

        cache.set(cooldown_key, 1, RESTART_COOLDOWN)
        # restart 带 t=10 优雅停止宽限，Docker 可能 10s+ 才应答，超时须放宽
        conn = UnixHTTPConnection(sock_path, timeout=60)
        err_msg = ""
        success = False
        try:
            try:
                conn.request("POST", f"/v1.24/containers/{name}/restart?t=10")
                resp = conn.getresponse()
                body = resp.read() or b""
                if resp.status in (200, 204):
                    success = True
                else:
                    err_msg = f"Docker 返回 {resp.status}：{body[:150].decode('utf-8', 'replace')}"
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            err_msg = f"重启请求失败：{exc}"

        # 业务审计：成功失败都记，方便在"操作日志"里追溯
        try:
            from system.models import OperationLog

            OperationLog.objects.create(
                username=getattr(request.user, "username", ""),
                module="运维-容器",
                method="POST",
                path=request.path,
                body=json.dumps({"name": name}, ensure_ascii=False),
                ip=(request.META.get("HTTP_X_REAL_IP")
                    or request.META.get("REMOTE_ADDR") or "")[:64],
                agent=(request.META.get("HTTP_USER_AGENT") or "")[:200],
                status_code=200 if success else 500,
                detail=f"重启容器 {name} " + ("成功" if success else f"失败：{err_msg}"),
            )
        except Exception:  # noqa: BLE001 审计失败不影响主流程，但必须留痕
            logger.exception("写入容器重启审计日志失败")

        if not success:
            raise BizError(err_msg or "重启失败")

        # 清缓存，让前端重启后立刻拿到最新状态
        _container_cache["ts"] = 0
        _container_cache["data"] = None
        return ok({"name": name, "restarted": True})


urlpatterns = [
    path("ops/server-info/", ServerInfoView.as_view(), name="ops-server-info"),
    path("ops/containers/", ContainersView.as_view(), name="ops-containers"),
    path("ops/containers/restart/", ContainerRestartView.as_view(), name="ops-container-restart"),
    path("health/", HealthView.as_view(), name="health"),
]
