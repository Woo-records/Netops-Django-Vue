"""认证相关路由。"""
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth import verify_password, create_access_token, decode_token
from ..database import get_db
from ..models import User
from ..config import settings
from .audit import log_operation, client_ip_of


router = APIRouter(prefix="/api/auth", tags=["auth"])

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str


@router.post("/login", response_model=TokenResponse)
def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    u = db.query(User).filter(User.username == req.username).first()
    if not u or not verify_password(req.password, u.hashed_password):
        log_operation(db, req.username, "login", detail="登录失败：用户名或密码错误",
                      client_ip=client_ip_of(request))
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="用户名或密码错误")
    if not u.is_active:
        log_operation(db, req.username, "login", detail="登录失败：账号已禁用",
                      client_ip=client_ip_of(request))
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="账号已被禁用")
    log_operation(db, u.username, "login", detail="登录成功",
                  client_ip=client_ip_of(request))
    return TokenResponse(
        access_token=create_access_token(u.username),
        username=u.username,
    )


def get_current_user(token: str = Depends(oauth2_scheme),
                     db: Session = Depends(get_db)) -> User:
    username = decode_token(token)
    if not username:
        raise HTTPException(status_code=401, detail="无效或过期的 token")
    u = db.query(User).filter(User.username == username).first()
    if not u or not u.is_active:
        raise HTTPException(status_code=401, detail="用户不存在或已禁用")
    return u


@router.get("/me")
def me(current: User = Depends(get_current_user)):
    return {"username": current.username, "is_active": current.is_active}
