"""操作审计日志：查询接口。"""
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import OperationLog
from .auth import get_current_user


router = APIRouter(prefix="/api/oplogs", tags=["oplogs"],
                   dependencies=[Depends(get_current_user)])


class OpLogOut(BaseModel):
    id: int
    username: str
    action: str
    target: Optional[str]
    detail: Optional[str]
    client_ip: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True


class OpLogListOut(BaseModel):
    total: int
    items: List[OpLogOut]


ACTION_LABEL = {
    "login": "登录", "logout": "退出", "query": "查询",
    "create": "新建", "update": "修改", "delete": "删除", "collect": "采集",
}


@router.get("", response_model=OpLogListOut)
def list_oplogs(q: str = "", action: str = "",
                offset: int = 0, limit: int = 50,
                db: Session = Depends(get_db)):
    query = db.query(OperationLog)
    if q:
        like = f"%{q}%"
        query = query.filter(
            OperationLog.username.like(like) | OperationLog.target.like(like))
    if action:
        query = query.filter(OperationLog.action == action)
    total = query.count()
    items = query.order_by(OperationLog.id.desc()).offset(offset).limit(limit).all()
    return OpLogListOut(total=total, items=items)
