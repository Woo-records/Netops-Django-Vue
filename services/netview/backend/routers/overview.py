"""总览数据路由。"""
from datetime import datetime, timedelta
from typing import List

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import System, RawSession, CollectionLog
from .auth import get_current_user


router = APIRouter(prefix="/api/overview", tags=["overview"],
                   dependencies=[Depends(get_current_user)])


class SystemStat(BaseModel):
    id: int
    name: str
    type: str
    enabled: bool
    online_count: int
    last_collect_at: datetime | None
    last_collect_success: bool | None
    last_error: str | None


class TrendPoint(BaseModel):
    ts: datetime
    total: int


@router.get("")
def overview(db: Session = Depends(get_db)):
    """总览：各系统在线数 + 总在线用户数 + 跨系统用户数 + 采集状态。

    每个系统按各自最新的 collected_at 统计在线用户数，
    避免全局 latest_collect_at 只能命中部分系统的问题。

    性能：全部用 SQL 聚合（GROUP BY + COUNT / DISTINCT），不再把每个系统的
    最新快照会话整批 .all() 拉进 Python 去重，减少内存与传输。
    """
    # 各系统各自的最新采集时间
    latest_per_sys = dict(db.query(
        RawSession.system_id, func.max(RawSession.collected_at)
    ).group_by(RawSession.system_id).all())

    # 全局最新采集时间（仅用于展示，不作为过滤条件）
    latest_collect = max(latest_per_sys.values()) if latest_per_sys else None

    # 各系统最新快照的在线会话数（SQL 聚合，不拉行）
    from sqlalchemy import or_, and_
    online_cond = or_(*[
        and_(RawSession.system_id == sid, RawSession.collected_at == ts)
        for sid, ts in latest_per_sys.items()
    ])
    online_count_by_sys = dict(db.query(
        RawSession.system_id, func.count(RawSession.id)
    ).filter(online_cond).group_by(RawSession.system_id).all()) if latest_per_sys else {}

    # 跨系统去重：user_name > mac > ip（COALESCE 取第一个非空）
    # 归一化：去域前缀(域\user)与 UPN 后缀(user@domain)、统一小写，
    # 使 user / User / DOMAIN\user / user@domain.com 算同一人。
    # 排除无认证设备：user_name 为 'unknown computer' 或纯 IP 格式的会话
    # （AC 侧未认证终端），这些不是真实用户，不计入在线用户数。
    unique_online = 0
    if latest_per_sys:
        base = func.coalesce(RawSession.user_name, RawSession.mac, RawSession.ip)
        # 过滤无认证：unknown computer / 纯 IP 用户名
        from sqlalchemy import and_
        auth_cond = and_(
            online_cond,
            # 排除 user_name 为 'unknown computer'
            ~func.lower(func.coalesce(RawSession.user_name, "")).like("unknown computer"),
            # 排除 user_name 为纯 IP（x.x.x.x）
            ~RawSession.user_name.op("REGEXP")(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}$"),
        )
        norm = func.lower(func.substring_index(
            func.substring_index(base, "\\", -1), "@", 1))
        unique_online = db.query(
            func.count(func.distinct(norm))
        ).filter(auth_cond).scalar() or 0

    systems: List[SystemStat] = []
    for sys_obj in db.query(System).order_by(System.id).all():
        online = online_count_by_sys.get(sys_obj.id, 0)

        last_log = db.query(CollectionLog).filter(
            CollectionLog.system_id == sys_obj.id
        ).order_by(CollectionLog.started_at.desc()).first()

        systems.append(SystemStat(
            id=sys_obj.id,
            name=sys_obj.name,
            type=sys_obj.type,
            enabled=sys_obj.enabled,
            online_count=online,
            last_collect_at=last_log.finished_at if last_log else None,
            last_collect_success=last_log.success if last_log else None,
            last_error=last_log.error if last_log else None,
        ))

    total_online = sum(s.online_count for s in systems)

    return {
        "latest_collect_at": latest_collect,
        "total_online_sessions": total_online,
        "unique_online_users": unique_online,
        "systems": [s.dict() for s in systems],
    }


@router.get("/trend", response_model=List[TrendPoint])
def trend(hours: int = Query(24, ge=1, le=168),
          db: Session = Depends(get_db)):
    """过去 N 小时内每次采集的总在线会话数趋势。

    由于各系统采集完成时间略有差异(毫秒级),直接按 collected_at 分组会
    产生很多碎点。这里用 Python 按 1 分钟时间桶聚合(跨 MySQL/SQLite 通用,
    不依赖 date_trunc 等数据库专有函数)。
    """
    since = datetime.now() - timedelta(hours=hours)
    rows = db.query(
        RawSession.collected_at, func.count(RawSession.id)
    ).filter(
        RawSession.collected_at >= since
    ).group_by(RawSession.collected_at).order_by(
        RawSession.collected_at
    ).all()

    buckets = {}
    for ts, cnt in rows:
        key = ts.replace(second=0, microsecond=0)
        buckets[key] = buckets.get(key, 0) + cnt
    return [TrendPoint(ts=k, total=v) for k, v in sorted(buckets.items())]
