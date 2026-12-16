"""系统配置与系统级数据路由。"""
from datetime import datetime
from typing import List, Optional, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import System, RawSession, CollectionLog
from .auth import get_current_user
from .audit import log_operation, client_ip_of


router = APIRouter(prefix="/api/systems", tags=["systems"],
                   dependencies=[Depends(get_current_user)])


class SystemOut(BaseModel):
    id: int
    name: str
    type: str
    base_url: Optional[str] = None
    username: Optional[str] = None
    enabled: bool
    extra: Optional[Any] = None
    has_credential: bool  # 不直接回显密码
    last_collect_at: Optional[datetime] = None
    last_collect_success: Optional[bool] = None

    class Config:
        from_attributes = True


class SystemListOut(BaseModel):
    total: int
    items: List[SystemOut]


class SystemUpdate(BaseModel):
    name: Optional[str] = None
    base_url: Optional[str] = None
    username: Optional[str] = None
    credential: Optional[str] = None  # 传空字符串/None 表示不修改
    enabled: Optional[bool] = None
    extra: Optional[dict] = None


class SystemCreate(SystemUpdate):
    name: str
    type: str  # ac / aruba_mm / atrust


class SessionOut(BaseModel):
    id: int
    system_id: int
    session_id: Optional[str]
    user_name: Optional[str]
    display_name: Optional[str] = None
    ip: Optional[str]
    mac: Optional[str]
    device: Optional[str]
    ap_name: Optional[str] = None
    os: Optional[str] = None
    browser: Optional[str] = None
    node: Optional[str] = None
    group_path: Optional[str] = None
    remote_ip: Optional[str] = None
    virtual_ip: Optional[str] = None
    login_at: Optional[datetime]
    duration_seconds: Optional[int]
    traffic_in_bytes: Optional[int]
    traffic_out_bytes: Optional[int]
    collected_at: datetime

    class Config:
        from_attributes = True


class LogOut(BaseModel):
    id: int
    system_id: int
    started_at: datetime
    finished_at: Optional[datetime]
    success: bool
    user_count: int
    error: Optional[str]

    class Config:
        from_attributes = True


def _to_out(s: System, db: Session = None) -> SystemOut:
    # API 账号/密码属敏感信息，默认在服务端 .env 配置，此处不向前端回显
    # has_credential 同时考虑 DB 凭据与 .env 全局凭据（AC_* / ARUBA_* / ATRUST_*）
    import os
    from ..config import settings
    has_global = False
    if s.type == "ac":
        has_global = bool(settings.AC_USER and settings.AC_PASSWORD)
    elif s.type == "aruba_mm":
        has_global = bool(settings.ARUBA_DB_USER and settings.ARUBA_DB_PASSWORD)
    elif s.type == "atrust":
        has_global = bool(os.environ.get("ATRUST_USER") and os.environ.get("ATRUST_PASSWORD"))

    # 最近采集状态（来自最近一条采集日志）
    last_collect_at = None
    last_collect_success = None
    if db is not None:
        last_log = db.query(CollectionLog).filter(
            CollectionLog.system_id == s.id
        ).order_by(CollectionLog.started_at.desc()).first()
        if last_log:
            last_collect_at = last_log.finished_at or last_log.started_at
            last_collect_success = last_log.success

    return SystemOut(
        id=s.id,
        name=s.name,
        type=s.type,
        base_url=s.base_url,
        username=None,
        enabled=s.enabled,
        extra=s.extra,
        has_credential=bool(s.credential) or has_global,
        last_collect_at=last_collect_at,
        last_collect_success=last_collect_success,
    )


@router.get("", response_model=SystemListOut)
def list_systems(offset: int = 0, limit: int = 100,
                 db: Session = Depends(get_db)):
    q = db.query(System)
    total = q.count()
    items = q.order_by(System.id).offset(offset).limit(limit).all()
    return SystemListOut(total=total, items=[_to_out(s, db) for s in items])


@router.post("", response_model=SystemOut)
def create_system(req: SystemCreate, request: Request,
                  current=Depends(get_current_user),
                  db: Session = Depends(get_db)):
    if db.query(System).filter(System.name == req.name).first():
        raise HTTPException(400, f"系统名 {req.name} 已存在")
    s = System(
        name=req.name, type=req.type,
        base_url=req.base_url, username=req.username,
        credential=req.credential, enabled=req.enabled if req.enabled is not None else True,
        extra=req.extra or {},
    )
    db.add(s); db.commit(); db.refresh(s)
    log_operation(db, current.username, "create", target=req.name,
                  detail=f"新建系统 type={req.type} base_url={req.base_url or '-'}",
                  client_ip=client_ip_of(request))
    return _to_out(s, db)


@router.put("/{sid}", response_model=SystemOut)
def update_system(sid: int, req: SystemUpdate, request: Request,
                  current=Depends(get_current_user),
                  db: Session = Depends(get_db)):
    s = db.query(System).filter(System.id == sid).first()
    if not s:
        raise HTTPException(404, "系统不存在")
    changed = []
    for k, v in req.dict(exclude_unset=True).items():
        if k == "credential" and (v is None or v == ""):
            continue
        setattr(s, k, v)
        changed.append(k)
    db.commit(); db.refresh(s)
    log_operation(db, current.username, "update", target=s.name,
                  detail="修改字段: " + ",".join(changed or ["-"]),
                  client_ip=client_ip_of(request))
    return _to_out(s, db)


@router.delete("/{sid}")
def delete_system(sid: int, request: Request,
                  current=Depends(get_current_user),
                  db: Session = Depends(get_db)):
    s = db.query(System).filter(System.id == sid).first()
    if not s:
        raise HTTPException(404, "系统不存在")
    name = s.name
    db.delete(s); db.commit()
    log_operation(db, current.username, "delete", target=name,
                  detail="删除系统及关联采集数据", client_ip=client_ip_of(request))
    return {"ok": True}


@router.get("/{sid}/users")
def system_online_users(sid: int, limit: int = 50, offset: int = 0,
                        q: str = "", db: Session = Depends(get_db)):
    """某系统最新一次采集的在线用户列表（分页，返回 {total, items}）。

    q 可选，按用户名 / 中文名 / IP / MAC / 设备名 模糊过滤当前系统在线用户。
    """
    s = db.query(System).filter(System.id == sid).first()
    if not s:
        raise HTTPException(404, "系统不存在")
    latest = db.query(func.max(RawSession.collected_at)).filter(
        RawSession.system_id == sid
    ).scalar()
    if not latest:
        return {"total": 0, "items": []}
    query = db.query(RawSession).filter(
        RawSession.system_id == sid,
        RawSession.collected_at == latest,
    )
    if q:
        like = f"%{q}%"
        query = query.filter(
            (RawSession.user_name.ilike(like)) |
            (RawSession.display_name.ilike(like)) |
            (RawSession.ip.ilike(like)) |
            (RawSession.mac.ilike(like)) |
            (RawSession.device.ilike(like))
        )
    total = query.count()
    rows = query.order_by(RawSession.id).offset(offset).limit(limit).all()

    def _out(r: RawSession) -> SessionOut:
        o = SessionOut.from_orm(r)
        # display_name 回退：aTrust 历史数据中文名存于 raw，列值为空时从 raw 补
        if not o.display_name and isinstance(r.raw, dict):
            o.display_name = r.raw.get("display_name")
        return o

    return {"total": total, "items": [_out(r) for r in rows]}


@router.get("/{sid}/logs", response_model=List[LogOut])
def system_logs(sid: int, limit: int = 50,
                db: Session = Depends(get_db)):
    return db.query(CollectionLog).filter(
        CollectionLog.system_id == sid
    ).order_by(CollectionLog.started_at.desc()).limit(limit).all()


@router.delete("/{sid}/logs/{log_id}")
def delete_log(sid: int, log_id: int, request: Request,
               current=Depends(get_current_user),
               db: Session = Depends(get_db)):
    """删除指定系统的一条采集日志。"""
    log = db.query(CollectionLog).filter(
        CollectionLog.id == log_id,
        CollectionLog.system_id == sid,
    ).first()
    if not log:
        raise HTTPException(404, "日志不存在")
    db.delete(log); db.commit()
    log_operation(db, current.username, "delete", target=f"采集日志#{log_id}",
                  detail=f"删除系统 {sid} 的一条采集日志", client_ip=client_ip_of(request))
    return {"ok": True}
