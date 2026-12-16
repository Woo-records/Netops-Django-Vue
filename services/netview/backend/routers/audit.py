"""操作审计日志写入 helper（独立模块，避免循环导入）。"""
from ..models import OperationLog


def log_operation(db, username: str, action: str,
                  target: str = None, detail: str = None, client_ip: str = None):
    """记录一条操作日志。失败不影响主流程。"""
    try:
        db.add(OperationLog(
            username=username, action=action, target=target,
            detail=detail, client_ip=client_ip,
        ))
        db.commit()
    except Exception:
        db.rollback()


def client_ip_of(request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else None
