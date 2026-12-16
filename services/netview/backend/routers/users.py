"""跨系统统一用户路由。"""
from datetime import datetime
from typing import List, Optional
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import UnifiedUser, RawSession, System
from .auth import get_current_user


router = APIRouter(prefix="/api/users", tags=["users"],
                   dependencies=[Depends(get_current_user)])


# 进程级快照缓存：避免 list_users / user_detail 每次重复全表扫描最新快照。
# 以「各系统最新 collected_at 的最大值 + 时间戳」为校验键，采集写入新数据后
# max(collected_at) 变化即自动失效，无需显式清理。TTL 兜底防止极端时钟回拨。
_SNAPSHOT_CACHE = {"key": None, "data": [], "at": 0.0}
_SNAPSHOT_TTL = 30.0  # 秒


class UnifiedUserOut(BaseModel):
    id: int
    user_name: Optional[str]
    display_name: Optional[str]
    mac: Optional[str]
    ip: Optional[str]
    department: Optional[str]
    last_seen_at: Optional[datetime]
    last_seen_system_id: Optional[int]
    online_systems: Optional[List[int]]
    online_session_count: int = 0
    # 各系统在线会话数
    sessions_per_system: dict = {}

    # 设备级搜索附加字段（q 模糊搜索返回设备粒度时填充）
    system_id: Optional[int] = None
    system_name: Optional[str] = None
    device: Optional[str] = None
    login_at: Optional[datetime] = None
    unified_id: Optional[int] = None

    class Config:
        from_attributes = True


class UnifiedUserListOut(BaseModel):
    total: int
    items: List[UnifiedUserOut]


def _latest_collect_at(db: Session) -> Optional[datetime]:
    """全局最新采集时间(仅用于展示)。"""
    return db.query(func.max(RawSession.collected_at)).scalar()


def _latest_snapshot_sessions(db: Session) -> List[RawSession]:
    """各系统各自最新一次采集快照的所有会话(避免全局 latest 漏数据)。

    带进程级缓存：先查一个轻量 max(collected_at)（走索引），与缓存键一致则
    直接复用缓存会话列表，避免每个 uid 详情请求都全表扫描几千条。
    """
    latest_per_sys = db.query(
        RawSession.system_id, func.max(RawSession.collected_at)
    ).group_by(RawSession.system_id).all()
    if not latest_per_sys:
        return []
    # 缓存键：所有系统最新时间戳的最大值（采集后此值变化即失效）
    key = max(ts for _, ts in latest_per_sys)
    now = time.time()
    if (_SNAPSHOT_CACHE["key"] == key
            and now - _SNAPSHOT_CACHE["at"] < _SNAPSHOT_TTL):
        return _SNAPSHOT_CACHE["data"]

    from sqlalchemy import or_
    conds = []
    for sid, ts in latest_per_sys:
        conds.append((RawSession.system_id == sid) & (RawSession.collected_at == ts))
    data = db.query(RawSession).filter(or_(*conds)).all()
    _SNAPSHOT_CACHE["key"] = key
    _SNAPSHOT_CACHE["data"] = data
    _SNAPSHOT_CACHE["at"] = now
    return data


@router.get("", response_model=UnifiedUserListOut)
def list_users(q: str = "", exact: str = "", limit: int = 50, offset: int = 0,
               db: Session = Depends(get_db)):
    """统一用户列表（分页）。

    q 支持按 user_name / display_name(中文) / ip / mac 模糊搜索。
    exact 支持多值精准检索：逗号/空格/换行分隔的多个 IP 或用户名，
    直接在最新快照 RawSession 里精准匹配 ip 或 user_name（不模糊），
    命中所有在线设备的真实 IP（而非 UnifiedUser 的单一聚合 IP）。
    online_session_count / sessions_per_system 基于各系统最新快照计算。
    """
    # 精准检索：直接查最新快照 RawSession，能命中同一用户多设备的每个 IP
    if exact:
        import re
        terms = [t for t in re.split(r"[,，\s]+", exact.strip()) if t]
        snap = _latest_snapshot_sessions(db)
        if terms and snap:
            # 精准匹配 ip（任一在线设备 IP）或归一化用户名（域\user / user@domain / user 等价）
            hit_sessions = [s for s in snap if any(
                (s.ip == t) or
                (s.user_name and s.user_name.split("\\")[-1].split("@")[0].lower() == t.lower())
                for t in terms
            )]
            # 去重：同一归一化用户名（或同一 IP）在 AC/Aruba/aTrust 多系统会重复，
            # 按用户名优先（无用户名则按 ip）只保留信息最全的一条（有 mac > 有 display_name）。
            best = {}
            for s in hit_sessions:
                if s.user_name:
                    key = ("u", s.user_name.split("\\")[-1].split("@")[0].lower())
                else:
                    key = ("ip", s.ip)
                cur = best.get(key)
                if cur is None:
                    best[key] = s
                else:
                    # 保留信息更全的一条
                    def score(x):
                        return (1 if x.mac else 0) + (1 if x.display_name else 0)
                    if score(s) > score(cur):
                        best[key] = s
            result = []
            for s in best.values():
                result.append(UnifiedUserOut(
                    id=s.id,
                    user_name=s.user_name,
                    display_name=s.display_name,
                    mac=s.mac,
                    ip=s.ip,
                    department=None,
                    last_seen_at=s.collected_at,
                    last_seen_system_id=s.system_id,
                    online_systems=[s.system_id],
                    online_session_count=1,
                    sessions_per_system={s.system_id: 1},
                ))
            return UnifiedUserListOut(total=len(result), items=result)
        return UnifiedUserListOut(total=0, items=[])

    if q:
        # 设备级搜索：直接在最新快照里按 user_name/display_name/ip/mac 模糊匹配，
        # 返回设备粒度结果（每台设备一行）并分页；排序上「其它用户名」优先、
        # 设备大户（如 test.user 名下有近百台设备）往后排。
        from collections import Counter
        ql = q.lower()
        snap = _latest_snapshot_sessions(db)
        matched = [s for s in snap if (
            (s.ip and ql in (s.ip or "").lower()) or
            (s.mac and ql in (s.mac or "").lower()) or
            (s.user_name and ql in (s.user_name or "").lower()) or
            (s.display_name and ql in (s.display_name or "").lower())
        )]
        # 归一化用户名：域\user / user@domain / 大小写 统一为 user（小写）
        def _norm_name(n):
            return (n or "").split("\\")[-1].split("@")[0].lower()

        # 每个归一化用户名在最新快照中的总设备数（用于把设备大户往后排）
        dev_count = Counter(_norm_name(s.user_name) for s in snap if s.user_name)

        def _exact(s):
            uname = _norm_name(s.user_name)
            return ((s.ip or "") == q) or ((s.mac or "").lower() == ql) or uname == ql

        def _sort_key(s):
            return (
                0 if _exact(s) else 1,
                dev_count.get(_norm_name(s.user_name), 0),
                _norm_name(s.user_name),
                s.ip or "",
                s.mac or "",
            )

        matched.sort(key=_sort_key)
        total = len(matched)
        page_items = matched[offset:offset + limit]

        sys_map = {x.id: x.name for x in db.query(System).all()}
        # user_name(归一化) -> 首个 unified_user id，用于点击用户名打开详情
        uid_by_name = {}
        for uid, uname in db.query(UnifiedUser.id, UnifiedUser.user_name).all():
            if uname:
                k = uname.split("\\")[-1].split("@")[0].lower()
                uid_by_name.setdefault(k, uid)

        items = []
        for s in page_items:
            uname = s.user_name
            uid = uid_by_name.get(uname.split("\\")[-1].split("@")[0].lower()) if uname else None
            items.append(UnifiedUserOut(
                id=s.id,
                user_name=uname,
                display_name=s.display_name,
                mac=s.mac,
                ip=s.ip,
                department=None,
                last_seen_at=s.collected_at,
                last_seen_system_id=s.system_id,
                online_systems=[s.system_id],
                online_session_count=1,
                sessions_per_system={s.system_id: 1},
                system_id=s.system_id,
                system_name=sys_map.get(s.system_id, str(s.system_id)),
                device=s.device,
                login_at=s.login_at,
                unified_id=uid,
            ))
        return UnifiedUserListOut(total=total, items=items)

    query = db.query(UnifiedUser)

    # MySQL 不支持 NULLS LAST（PostgreSQL 语法），用 desc + 空值兜底排序
    total = query.count()
    users = query.order_by(
        UnifiedUser.last_seen_at.desc(), UnifiedUser.id.desc()
    ).offset(offset).limit(limit).all()

    snap = _latest_snapshot_sessions(db)

    # 按 user_name / mac / ip 三索引,任一命中即视为同一人
    sessions_by_key = {}
    for s in snap:
        for k in {s.user_name, s.mac, s.ip}:
            if k:
                sessions_by_key.setdefault(k, []).append(s)

    result = []
    for u in users:
        matched = []
        seen_sess_ids = set()
        for k in {u.user_name, u.mac, u.ip}:
            if not k:
                continue
            for s in sessions_by_key.get(k, []):
                if s.id in seen_sess_ids:
                    continue
                seen_sess_ids.add(s.id)
                matched.append(s)
        per_sys = {}
        for s in matched:
            per_sys[s.system_id] = per_sys.get(s.system_id, 0) + 1

        result.append(UnifiedUserOut(
            id=u.id,
            user_name=u.user_name,
            display_name=u.display_name,
            mac=u.mac,
            ip=u.ip,
            department=u.department,
            last_seen_at=u.last_seen_at,
            last_seen_system_id=u.last_seen_system_id,
            online_systems=u.online_systems or [],
            online_session_count=len(matched),
            sessions_per_system=per_sys,
        ))
    return UnifiedUserListOut(total=total, items=result)


@router.get("/{uid}")
def user_detail(uid: int, db: Session = Depends(get_db)):
    """用户详情：基本信息 + 各系统最新快照下的会话明细。"""
    u = db.query(UnifiedUser).filter(UnifiedUser.id == uid).first()
    if not u:
        raise HTTPException(404, "用户不存在")

    snap = _latest_snapshot_sessions(db)
    # 三字段任一命中
    matched = []
    seen_ids = set()
    for s in snap:
        if s.id in seen_ids:
            continue
        if (u.user_name and s.user_name == u.user_name) or \
           (u.mac and s.mac == u.mac) or \
           (u.ip and s.ip == u.ip):
            matched.append(s)
            seen_ids.add(s.id)

    sys_map = {s.id: s.name for s in db.query(System).all()}
    return {
        "user": {
            "id": u.id,
            "user_name": u.user_name,
            "mac": u.mac,
            "ip": u.ip,
            "department": u.department,
            "last_seen_at": u.last_seen_at,
            "online_systems": u.online_systems or [],
        },
        "sessions": [
            {
                "system_id": s.system_id,
                "system_name": sys_map.get(s.system_id, str(s.system_id)),
                "session_id": s.session_id,
                "ip": s.ip,
                "mac": s.mac,
                "device": s.device,
                "login_at": s.login_at,
                "duration_seconds": s.duration_seconds,
                "traffic_in_bytes": s.traffic_in_bytes,
                "traffic_out_bytes": s.traffic_out_bytes,
                "collected_at": s.collected_at,
            }
            for s in matched
        ],
    }


@router.put("/{uid}/department")
def update_department(uid: int, body: dict, db: Session = Depends(get_db)):
    u = db.query(UnifiedUser).filter(UnifiedUser.id == uid).first()
    if not u:
        raise HTTPException(404, "用户不存在")
    u.department = body.get("department", "")
    db.commit()
    return {"ok": True}
