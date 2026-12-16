"""数据模型设计。

设计思路：
1. systems —— 系统配置表，记录每个被采集系统（5个AC、1个MM、1个aTrust）
   存放访问地址、凭据（加密存储）、采集器类型等
2. raw_sessions —— 原始会话表，每个系统每次采集拉到的在线用户原始记录
   保留原始字段，便于排查问题；同时映射到标准字段
3. unified_users —— 跨系统统一用户视图
   通过 user_name / ip / mac 多字段关联，把同一人在不同系统的会话串起来
4. collection_logs —— 采集日志表，记录每次采集的成功/失败/数量
"""
from datetime import datetime
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, Boolean, ForeignKey,
    JSON, Index, UniqueConstraint
)
from sqlalchemy.orm import relationship

from .database import Base


class System(Base):
    """被采集系统配置。"""
    __tablename__ = "systems"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), unique=True, nullable=False, comment="系统名称，如 深信服AC-01")
    type = Column(String(20), nullable=False, comment="系统类型: ac / aruba_mm / atrust")
    base_url = Column(String(255), nullable=True, comment="API 地址")
    username = Column(String(100), nullable=True, comment="API 账号")
    # 真实环境应使用密钥管理服务或对称加密，此处为简化示例直接存明文，部署时请改用 vault 或加密字段
    credential = Column(Text, nullable=True, comment="API 密码或 token")
    enabled = Column(Boolean, default=True, comment="是否启用采集")
    extra = Column(JSON, nullable=True, comment="扩展配置，如端口、租户ID等")

    sessions = relationship("RawSession", back_populates="system", cascade="all, delete-orphan")
    logs = relationship("CollectionLog", back_populates="system", cascade="all, delete-orphan")

    __repr__ = lambda self: f"<System {self.name}>"


class RawSession(Base):
    """原始会话记录。每次采集每个在线用户一行。

    注意：这里不维护"长会话"，每次采集插入当前快照。
    通过 collected_at + system_id + session_id 唯一标识。
    历史快照用于趋势分析与下线时间推断。
    """
    __tablename__ = "raw_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    system_id = Column(Integer, ForeignKey("systems.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(200), nullable=True, comment="系统侧的会话 ID")
    user_name = Column(String(200), nullable=True, index=True, comment="用户名")
    display_name = Column(String(200), nullable=True, index=True, comment="中文姓名(来自 AD displayName)")
    ip = Column(String(64), nullable=True, index=True, comment="用户 IP")
    mac = Column(String(32), nullable=True, index=True, comment="用户 MAC")
    device = Column(String(200), nullable=True, comment="设备/主机名")
    # 网络类型：wired(有线) / wireless(无线) / vpn(VPN) / guest(访客) / unknown
    network_type = Column(String(20), nullable=True, index=True, comment="网络接入类型")
    login_at = Column(DateTime, nullable=True, comment="系统侧登录时间")
    duration_seconds = Column(Integer, nullable=True, comment="在线时长秒")
    traffic_in_bytes = Column(Integer, nullable=True, comment="入向流量字节")
    traffic_out_bytes = Column(Integer, nullable=True, comment="出向流量字节")
    raw = Column(JSON, nullable=True, comment="原始 API 响应，便于排查")
    collected_at = Column(DateTime, default=datetime.now, nullable=False, index=True)

    system = relationship("System", back_populates="sessions")

    @property
    def ap_name(self):
        """客户端所在 AP 名称（存于 raw JSON 的 ap_name 字段，Aruba 无线）。"""
        if isinstance(self.raw, dict):
            return self.raw.get("ap_name")
        return None

    @property
    def os(self):
        """客户端操作系统（存于 raw JSON，aTrust）。"""
        if isinstance(self.raw, dict):
            return self.raw.get("os")
        return None

    @property
    def browser(self):
        """客户端类型（存于 raw JSON，aTrust）。"""
        if isinstance(self.raw, dict):
            return self.raw.get("browser")
        return None

    @property
    def node(self):
        """接入节点（存于 raw JSON，aTrust 主/备网关）。"""
        if isinstance(self.raw, dict):
            return self.raw.get("node")
        return None

    @property
    def group_path(self):
        """所属组织架构路径（存于 raw JSON，aTrust groupPath）。"""
        if isinstance(self.raw, dict):
            return self.raw.get("group_path")
        return None

    @property
    def remote_ip(self):
        """登录源 IP（存于 raw JSON，aTrust remoteIp）。"""
        if isinstance(self.raw, dict):
            return self.raw.get("remote_ip")
        return None

    @property
    def virtual_ip(self):
        """虚拟 IP（存于 raw JSON，aTrust vips[].ip）。"""
        if isinstance(self.raw, dict):
            return self.raw.get("virtual_ip")
        return None

    __table_args__ = (
        Index("ix_raw_sessions_sys_collected", "system_id", "collected_at"),
    )


class UnifiedUser(Base):
    """跨系统统一用户。

    关联键优先级：user_name > mac > ip
    只要任一关键字段匹配且源系统不同,认为是同一人跨系统接入。
    每次采集后由 reconciliation 任务刷新。
    """
    __tablename__ = "unified_users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_name = Column(String(200), nullable=True, index=True)
    display_name = Column(String(200), nullable=True, index=True, comment="中文姓名(AD displayName)")
    mac = Column(String(32), nullable=True, index=True)
    ip = Column(String(64), nullable=True, index=True)
    department = Column(String(200), nullable=True, comment="部门，可后续手工补充")
    last_seen_at = Column(DateTime, nullable=True, comment="最后在线时间")
    last_seen_system_id = Column(Integer, ForeignKey("systems.id"), nullable=True)
    online_systems = Column(JSON, nullable=True, comment="当前在线的系统ID列表")

    __table_args__ = (
        UniqueConstraint("user_name", "mac", name="uq_unified_user_name_mac"),
    )


class CollectionLog(Base):
    """采集日志，每次采集一条。"""
    __tablename__ = "collection_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    system_id = Column(Integer, ForeignKey("systems.id", ondelete="CASCADE"), nullable=False, index=True)
    started_at = Column(DateTime, default=datetime.now, nullable=False)
    finished_at = Column(DateTime, nullable=True)
    success = Column(Boolean, nullable=False, default=False)
    user_count = Column(Integer, default=0)
    error = Column(Text, nullable=True)

    system = relationship("System", back_populates="logs")


class User(Base):
    """Dashboard 登录账号。"""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(100), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)


class OperationLog(Base):
    """操作审计日志：记录登录、查询、修改等用户操作。"""
    __tablename__ = "operation_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(100), index=True, nullable=False, comment="操作人")
    action = Column(String(50), index=True, nullable=False, comment="动作: login/query/create/update/delete/collect")
    target = Column(String(200), nullable=True, comment="操作对象，如系统名/用户名")
    detail = Column(Text, nullable=True, comment="详情")
    client_ip = Column(String(64), nullable=True, comment="来源 IP")
    created_at = Column(DateTime, default=datetime.now, index=True)
