"""操作日志中间件（精简版）。

原实现把完整请求体 + 完整响应体都塞进数据库，一张日志表很快上 GB，
而且每条写库都在请求链路上同步执行。

改动：
1. 只记录写操作（GET 不记），并且响应体只存状态码与错误信息；
2. 请求体截断到 2000 字符，敏感字段脱敏；
3. 通过线程池异步落库，不阻塞接口响应；
4. 可通过 settings.OPERATION_LOG_ENABLED 一键关闭。
"""
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from core.log_redaction import (log_text, mask as _mask, payload_secrets,
                                request_body_text, request_payload, request_secrets)

logger = logging.getLogger("netops")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="oplog")

# 登录/登出/改密已有独立的登录日志，不再写操作日志（否则首页"最近操作"全是 login）
SKIP_PATHS = re.compile(r"^/(api/(auth|token|captcha|schema|docs)|static|media)/")
MAX_BODY = 2000

# 只统计真正有用的业务模块列表页；内部接口 / 静态资源 / 自动刷新一律不算
VISIT_PATHS = {
    "/api/assets/": "设备管理",
    "/api/device_check/": "设备巡检",
    "/api/config_backup/": "配置备份",
    "/api/port_search/": "端口搜索",
    "/api/aduser_mgt/": "账号管理",
    "/api/aduser_create/": "账号创建",
    "/api/haiwai/": "海外开通",
    "/api/supplier/": "供应商管理",
    "/api/alert_record/": "告警通知",
    "/api/snmp_oid/": "SNMP指标配置",
    "/api/snmp_threshold/": "SNMP告警阈值",
    "/api/internet_line/": "外网线路",
    "/api/wangduan/": "网段管理",
    "/api/system_link/": "系统链接",
}


def _write(record):
    from system.models import OperationLog

    try:
        OperationLog.objects.create(**record)
    except Exception as exc:  # noqa: BLE001
        # DB error strings may include SQL values. Never print exception payloads.
        logger.error("写入操作日志失败（%s）", type(exc).__name__)
        from core.oplog import _fallback_to_file
        _fallback_to_file(record.get("module", ""), "请求操作日志", record.get("detail", ""),
                          record.get("status_code", 500), record=record)


def _count_visit(path):
    """累计模块访问次数；写库失败静默，不影响页面响应。"""
    try:
        from system.models import ModuleVisit

        obj, _created = ModuleVisit.objects.get_or_create(path=path,
                                                          defaults={"name": VISIT_PATHS[path]})
        ModuleVisit.objects.filter(pk=obj.pk).update(
            count=F("count") + 1, last_visit=timezone.now())
    except Exception:  # noqa: BLE001
        logger.debug("记录模块访问次数失败：%s", path, exc_info=True)


class OperationLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Cache only the redacted summary and secret set before DRF consumes its
        # stream. Never attach raw bodies or secrets to asynchronous log jobs.
        enabled = getattr(settings, "OPERATION_LOG_ENABLED", True)
        tracked = (enabled and request.method not in ("GET", "HEAD", "OPTIONS")
                   and not SKIP_PATHS.match(request.path))
        secrets = request_secrets(request) if tracked else ()
        body = request_body_text(request, MAX_BODY) if tracked else ""
        response = self.get_response(request)
        if not getattr(settings, "OPERATION_LOG_ENABLED", True):
            return response
        if request.method in ("GET", "HEAD", "OPTIONS") or SKIP_PATHS.match(request.path):
            # 页面每 30/60 秒的静默自动刷新不算一次"访问"
            if (request.method == "GET" and request.path in VISIT_PATHS
                    and not request.META.get("HTTP_X_SILENT_REFRESH")):
                _pool.submit(_count_visit, request.path)
            return response
        # 业务代码已写过带明细的日志（如 Excel 导入），不再重复记一条只有路径的
        if getattr(request, "_oplog_skip", False):
            return response

        user = getattr(request, "user", None)
        record = {
            "username": getattr(user, "username", "") if getattr(user, "is_authenticated", False) else "",
            "method": request.method,
            "path": request.path[:500],
            "body": body,
            # X-Real-IP 由 nginx 用 $remote_addr 覆盖写入，XFF 首段可被客户端伪造
            "ip": (request.META.get("HTTP_X_REAL_IP")
                   or request.META.get("REMOTE_ADDR") or "")[:64],
            "status_code": response.status_code,
            "agent": request.META.get("HTTP_USER_AGENT", "")[:200],
            "module": request.path.split("/")[2] if request.path.count("/") > 2 else "",
            "detail": _error_detail(response, request),
        }
        limits = {"path": 500, "agent": 200, "body": MAX_BODY, "detail": 2000}
        record = {key: log_text(value, limits.get(key, 200), secrets)
                  if isinstance(value, str) else value for key, value in record.items()}
        _pool.submit(_write, record)
        return response


def _error_detail(response, request=None):
    """接口失败时把后端返回的原因存进「错误详情」，排查不用再去翻容器日志。

    业务异常（BizError）走 HTTP 200 + code!=0，所以不能只看状态码。
    """
    try:
        if not getattr(response, "content", None):
            return ""
        text = response.content.decode("utf-8", "ignore")
        if not text.startswith("{"):
            return ""
        payload = json.loads(text)
        if not isinstance(payload, dict):
            return ""
        if response.status_code < 400 and payload.get("code") in (0, 2000, None):
            return ""
        if request is not None and request_payload(request) is None:
            return "[error detail withheld: unstructured request body]"
        message = payload.get("msg") or payload.get("detail") or ""
        secrets = request_secrets(request) if request is not None else ()
        if secrets is not None:
            secrets += payload_secrets(payload)
        return log_text(message, 2000, secrets)
    except Exception:  # noqa: BLE001
        return ""
