"""Operation-log helper. All database/file channels share the redaction boundary."""
import logging

from django.conf import settings
from core.log_redaction import log_text, payload_secrets, request_secrets

logger = logging.getLogger("netops")
MAX_DETAIL = 8000


def _fallback_to_file(module, message, detail, status_code, *, record=None):
    """Append minimal actor/event evidence, never exception payloads or raw values."""
    import json
    import os
    from datetime import datetime

    try:
        record = record or {}
        try:
            secrets = payload_secrets((module, message, detail, record))
        except Exception:
            secrets = None
        log_dir = os.getenv("LOG_DIR") or os.path.join(str(settings.BASE_DIR), "logs")
        os.makedirs(log_dir, exist_ok=True)
        data = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "module": log_text(module, 50, secrets),
            "message": log_text(message, 1000, secrets),
            "detail": log_text(detail or "", MAX_DETAIL, secrets),
            "status_code": status_code,
        }
        for key, limit in (("username", 200), ("method", 8), ("path", 500),
                           ("ip", 64), ("agent", 200), ("body", 2000)):
            if key in record:
                data[key] = log_text(record[key], limit, secrets)
        line = json.dumps(data, ensure_ascii=False)
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(os.path.join(log_dir, "oplog_fallback.log"), flags, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except Exception:  # noqa: BLE001
        logger.error("操作日志兜底转存同样失败（异常内容已省略）")
        return False


def write_operation_log(request, *, module="", message="", detail="",
                        status_code=400, method=None, path=None):
    """Write a redacted event without altering business data or responses."""
    if not getattr(settings, "OPERATION_LOG_ENABLED", True):
        return False
    secrets = request_secrets(request)
    try:
        if secrets is not None:
            secrets += payload_secrets((message, detail))
    except Exception:
        secrets = None
    safe_message = log_text(message or "", MAX_DETAIL, secrets)
    safe_detail = log_text(detail or "", MAX_DETAIL, secrets)
    text = "\n".join(value for value in (safe_message, safe_detail) if value)[:MAX_DETAIL]
    user = getattr(request, "user", None)
    meta = getattr(request, "META", {}) or {}
    record = {
        "username": log_text(getattr(user, "username", "") if getattr(user, "is_authenticated", False) else "", 50, secrets),
        "module": log_text(module or "", 50, secrets),
        "method": log_text(method or getattr(request, "method", "POST"), 8, secrets),
        "path": log_text(path or getattr(request, "path", ""), 500, secrets),
        "body": "",
        # nginx overwrites X-Real-IP. Client-supplied XFF is not an actor identity.
        "ip": log_text(meta.get("HTTP_X_REAL_IP") or meta.get("REMOTE_ADDR") or "", 64, secrets),
        "agent": log_text(meta.get("HTTP_USER_AGENT", ""), 200, secrets),
        "status_code": status_code,
        "detail": text,
    }
    try:
        from system.models import OperationLog
        OperationLog.objects.create(**record)
        written = True
    except Exception as exc:  # noqa: BLE001
        logger.error("写入操作日志失败，转存兜底文件（%s）", type(exc).__name__)
        written = _fallback_to_file(record["module"], safe_message, safe_detail,
                                    status_code, record=record)
    if written:
        # DRF and middleware use different wrappers. Mark both only after persistence.
        for target in (request, getattr(request, "_request", None)):
            if target is not None:
                target._oplog_skip = True
    return written


__all__ = ["write_operation_log"]
