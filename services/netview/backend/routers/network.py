"""网络视图路由 —— 4 个查询维度。

1. GET /api/network/ac        深信服 AC 所有数据（有线 + 无线 + 访客）
2. GET /api/network/wireless  无线数据（Aruba + AC 无线组，按 MAC 去重）
3. GET /api/network/vpn       VPN 数据（aTrust）
4. GET /api/network/user/{name}  单用户所有网络数据（跨 AC/Aruba/aTrust）
"""
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import System, RawSession
from .auth import get_current_user


router = APIRouter(prefix="/api/network", tags=["network"],
                   dependencies=[Depends(get_current_user)])


class SessionOut(BaseModel):
    system_id: int
    system_name: str
    system_type: str
    user_name: Optional[str]
    display_name: Optional[str]
    ip: Optional[str]
    mac: Optional[str]
    device: Optional[str]
    network_type: Optional[str]
    ap_name: Optional[str] = None
    login_at: Optional[datetime]
    collected_at: Optional[datetime]

    class Config:
        from_attributes = True


class PagedOut(BaseModel):
    total: int
    items: List[SessionOut]


def _latest_snapshot_sessions(db: Session) -> List[RawSession]:
    """各系统各自最新一次采集快照的所有会话。"""
    latest_per_sys = dict(db.query(
        RawSession.system_id, func.max(RawSession.collected_at)
    ).group_by(RawSession.system_id).all())
    if not latest_per_sys:
        return []
    conds = []
    for sid, ts in latest_per_sys.items():
        conds.append((RawSession.system_id == sid) & (RawSession.collected_at == ts))
    return db.query(RawSession).filter(or_(*conds)).all()


def _sys_map(db: Session) -> dict:
    return {s.id: s for s in db.query(System).all()}


def _to_out(s: RawSession, sysmap: dict) -> SessionOut:
    sys_obj = sysmap.get(s.system_id)
    # AP 名称存于 raw JSON 的 ap_name 字段（Aruba 无线）
    ap_name = None
    if isinstance(s.raw, dict):
        ap_name = s.raw.get("ap_name")
    return SessionOut(
        system_id=s.system_id,
        system_name=sys_obj.name if sys_obj else str(s.system_id),
        system_type=sys_obj.type if sys_obj else "",
        user_name=s.user_name,
        display_name=s.display_name,
        ip=s.ip,
        mac=s.mac,
        device=s.device,
        network_type=s.network_type,
        ap_name=ap_name,
        login_at=s.login_at,
        collected_at=s.collected_at,
    )


def _paginate(items: List[SessionOut], offset: int, limit: int) -> PagedOut:
    """通用分页切片。limit<=0 表示不分页（返回全部）。"""
    total = len(items)
    if limit and limit > 0:
        items = items[offset:offset + limit]
    return PagedOut(total=total, items=items)


@router.get("/ac", response_model=PagedOut)
def ac_all(offset: int = 0, limit: int = 200,
           db: Session = Depends(get_db)):
    """深信服 AC 所有数据（有线 + 无线 + 访客），分页返回。"""
    sysmap = _sys_map(db)
    ac_ids = [sid for sid, s in sysmap.items() if s.type == "ac"]
    snap = [s for s in _latest_snapshot_sessions(db) if s.system_id in ac_ids]
    out = [_to_out(s, sysmap) for s in snap]
    return _paginate(out, offset, limit)


@router.get("/wireless", response_model=PagedOut)
def wireless(offset: int = 0, limit: int = 200,
             db: Session = Depends(get_db)):
    """无线数据：Aruba 无线 + AC 无线组。

    不去重——同一用户的多台设备应全部展示（含各自所在 AP）。
    """
    sysmap = _sys_map(db)
    snap = _latest_snapshot_sessions(db)
    # Aruba 全部是 wireless；AC 里 network_type=wireless 的是无线组
    wireless_sessions = [
        s for s in snap
        if (sysmap.get(s.system_id) and sysmap[s.system_id].type == "aruba_mm")
        or s.network_type == "wireless"
    ]
    out = [_to_out(s, sysmap) for s in wireless_sessions]
    return _paginate(out, offset, limit)


@router.get("/vpn", response_model=PagedOut)
def vpn(offset: int = 0, limit: int = 200,
        db: Session = Depends(get_db)):
    """VPN 数据（aTrust），分页返回。"""
    sysmap = _sys_map(db)
    atrust_ids = [sid for sid, s in sysmap.items() if s.type == "atrust"]
    snap = [s for s in _latest_snapshot_sessions(db) if s.system_id in atrust_ids]
    out = [_to_out(s, sysmap) for s in snap]
    return _paginate(out, offset, limit)


@router.get("/user/{name}", response_model=dict)
def user_all(name: str, db: Session = Depends(get_db)):
    """单用户所有网络数据：跨 AC/Aruba/aTrust 的该用户全部会话。

    支持按中文名(display_name) / 英文账号(user_name) / MAC / IP 匹配。
    """
    from ..models import UnifiedUser
    sysmap = _sys_map(db)
    snap = _latest_snapshot_sessions(db)

    # 规范化：去 AD 域前缀，大小写不敏感匹配
    def norm(n):
        n = (n or "").strip()
        if "\\" in n:
            n = n.split("\\")[-1]
        return n.lower()

    target = norm(name)
    target_raw = (name or "").strip()

    # 若输入是中文名，先从 unified_users 反查账号集合（display_name -> user_names）
    matched_accounts: set = set()
    if target_raw and any('\u4e00' <= ch <= '\u9fff' for ch in target_raw):
        rows = db.query(UnifiedUser.user_name).filter(
            UnifiedUser.display_name == target_raw).all()
        matched_accounts = {r[0] for r in rows if r[0]}

    matched = []
    for s in snap:
        hit = (norm(s.user_name) == target) \
            or (s.display_name and s.display_name.strip() == target_raw) \
            or (s.user_name in matched_accounts) \
            or (s.mac and s.mac.lower() == name.lower()) \
            or (s.ip and s.ip == name)
        if hit:
            matched.append(s)

    # 按网络类型分组
    grouped = {"wired": [], "wireless": [], "vpn": [], "guest": []}
    for s in matched:
        t = s.network_type or "unknown"
        grouped.setdefault(t, []).append(_to_out(s, sysmap).dict())

    return {
        "query": name,
        "total": len(matched),
        "summary": {k: len(v) for k, v in grouped.items()},
        "sessions": {k: v for k, v in grouped.items() if v},
    }


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    """各维度计数统计（供前端顶部卡片）。"""
    sysmap = _sys_map(db)
    snap = _latest_snapshot_sessions(db)

    ac_ids = [sid for sid, s in sysmap.items() if s.type == "ac"]
    atrust_ids = [sid for sid, s in sysmap.items() if s.type == "atrust"]

    ac_count = sum(1 for s in snap if s.system_id in ac_ids)
    vpn_count = sum(1 for s in snap if s.system_id in atrust_ids)

    wireless_sessions = [
        s for s in snap
        if (sysmap.get(s.system_id) and sysmap[s.system_id].type == "aruba_mm")
        or s.network_type == "wireless"
    ]
    wireless_count = len(wireless_sessions)

    return {
        "ac": ac_count,
        "wireless": wireless_count,
        "vpn": vpn_count,
        "total": len(snap),
    }
