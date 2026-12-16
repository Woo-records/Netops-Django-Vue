"""跨系统用户关联器。

关联策略（按优先级，先命中先复用）：
1. 归一化账号 + MAC 同时匹配（同一人同一台设备）
2. 归一化账号（大小写不敏感）
3. MAC（统一成 aa:bb:cc:dd:ee:ff 后比较）
4. IP
5. 都没匹配上则新建 unified_user

账号归一化：剥域前缀（DOMAIN\\user）、剥 UPN 后缀（user@domain）、转小写。
MAC 归一化：小写 + 冒号分隔。AC 返回 A0-B1-C2-D3-E4-F5，Aruba 返回
a0:b1:c2:d3:e4:f5，不统一会被严格相等比较拆成两台设备。

每次采集后调用 reconcile_snapshot 刷新当前快照下的关联状态。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List

from sqlalchemy.orm import Session

from .ad import get_display_name, normalize_account
from .collectors.base import normalize_mac
from .models import RawSession, UnifiedUser


def _norm_name(user_name) -> str:
    """归一化用户名：剥域前缀 + 去 UPN 后缀 + 统一小写，作为匹配键。

    AC 有时返回 user、Aruba/aTrust 返回 User 或 DOMAIN\\user，
    同一人会被拆成多个 unified_user。归一化后归并，避免重复。
    """
    return normalize_account(user_name).lower().strip()


def _norm_mac(mac) -> str:
    """归一化 MAC；非法值返回空串（不参与匹配）。"""
    return normalize_mac(mac) or ""


def _richness(u: UnifiedUser):
    """主记录挑选权重：人工维护的部门 > 中文名 > 有 MAC > id 更早。"""
    return (
        1 if u.department else 0,
        1 if u.display_name else 0,
        1 if u.mac else 0,
        -(u.id or 0),
    )


def merge_duplicate_users(db: Session, rows: List[UnifiedUser]) -> List[UnifiedUser]:
    """合并同一归一化账号的多条 unified_user（清理历史脏数据）。

    早期版本先剥域前缀再入库，但历史行里可能还留着 DOMAIN\\xxx；
    按账号精确查不到就会新建一条，实测出现 janine.ma / qin.jiang 等各 3 行。
    这里按 norm 分组，保留信息最全的一条，把其余行的 mac/ip/display_name/
    department 合并进来后删除重复行，返回存活行。
    """
    groups: Dict[str, List[UnifiedUser]] = {}
    alive: List[UnifiedUser] = []

    for u in rows:
        norm = _norm_name(u.user_name)
        if norm:
            groups.setdefault(norm, []).append(u)
        else:
            alive.append(u)

    removed = 0
    for norm, group in groups.items():
        if len(group) == 1:
            keep = group[0]
            keep.user_name = norm
            alive.append(keep)
            continue

        group.sort(key=_richness, reverse=True)
        keep = group[0]
        for dup in group[1:]:
            if not keep.mac and dup.mac:
                keep.mac = dup.mac
            if not keep.ip and dup.ip:
                keep.ip = dup.ip
            if not keep.display_name and dup.display_name:
                keep.display_name = dup.display_name
            if not keep.department and dup.department:
                keep.department = dup.department
            if dup.last_seen_at and (
                not keep.last_seen_at or dup.last_seen_at > keep.last_seen_at
            ):
                keep.last_seen_at = dup.last_seen_at
                keep.last_seen_system_id = dup.last_seen_system_id
            merged = sorted(set((keep.online_systems or []) + (dup.online_systems or [])))
            keep.online_systems = merged or None
            db.delete(dup)
            removed += 1
        keep.user_name = norm
        alive.append(keep)

    if removed:
        db.flush()
    return alive


class _UserIndex:
    """一轮 reconcile 内的内存索引，避免每条会话都查一次库。

    unified_users 量级在几千行，一次性载入后按 norm/mac/ip 建索引，
    6758 条会话的匹配全部走 dict，耗时可忽略。
    """

    def __init__(self, rows: List[UnifiedUser]):
        self.by_id: Dict[int, UnifiedUser] = {}
        self.by_name: Dict[str, UnifiedUser] = {}
        self.by_mac: Dict[str, UnifiedUser] = {}
        self.by_ip: Dict[str, UnifiedUser] = {}
        for u in rows:
            self._register(u)

    def _register(self, u: UnifiedUser) -> None:
        self.by_id[u.id] = u
        name = _norm_name(u.user_name)
        if name:
            self.by_name.setdefault(name, u)
        mac = _norm_mac(u.mac)
        if mac:
            self.by_mac.setdefault(mac, u)
        if u.ip:
            self.by_ip.setdefault(u.ip, u)

    @staticmethod
    def _revive(u: UnifiedUser) -> None:
        """历史行补归一化值，保证后续严格比较能命中。"""
        if u.user_name:
            norm = _norm_name(u.user_name)
            if norm and u.user_name != norm:
                u.user_name = norm
        mac = _norm_mac(u.mac)
        if mac and u.mac != mac:
            u.mac = mac

    def find_or_create(self, db: Session, user_name, mac, ip) -> UnifiedUser:
        """按优先级查找/创建统一用户（存储统一用归一化值）。"""
        norm = _norm_name(user_name)
        mac = _norm_mac(mac)
        ip = (ip or "").strip() or None

        # 0. 账号 + MAC 同时命中：同一人同一台设备，优先复用
        if norm and mac:
            u = self.by_name.get(norm)
            if u is not None and _norm_mac(u.mac) == mac:
                self._revive(u)
                if not u.ip and ip:
                    u.ip = ip
                    self.by_ip.setdefault(ip, u)
                return u

        # 1. 账号命中：同一人的其它设备也归到这条，不再新建
        if norm:
            u = self.by_name.get(norm)
            if u is not None:
                self._revive(u)
                if not u.mac and mac:
                    u.mac = mac
                    self.by_mac.setdefault(mac, u)
                if not u.ip and ip:
                    u.ip = ip
                    self.by_ip.setdefault(ip, u)
                return u

        # 2. MAC 命中：先采到无账号会话、后续才带上账号的情况
        if mac:
            u = self.by_mac.get(mac)
            if u is not None:
                if not u.user_name and norm:
                    u.user_name = norm
                    self.by_name.setdefault(norm, u)
                if not u.ip and ip:
                    u.ip = ip
                    self.by_ip.setdefault(ip, u)
                return u

        # 3. IP 命中
        if ip:
            u = self.by_ip.get(ip)
            if u is not None:
                if not u.user_name and norm:
                    u.user_name = norm
                    self.by_name.setdefault(norm, u)
                if not u.mac and mac:
                    u.mac = mac
                    self.by_mac.setdefault(mac, u)
                return u

        # 4. 新建。reconcile 单线程执行且索引已覆盖，不会撞唯一约束
        u = UnifiedUser(user_name=norm or None, mac=mac or None, ip=ip)
        db.add(u)
        db.flush()
        self._register(u)
        return u


def _ensure_display_name(db: Session, u: UnifiedUser, user_name) -> None:
    """为统一用户补齐中文姓名（AD 反查，unified_users 作缓存）。

    只有 user_name 存在且 unified_users 里还没 display_name 时才查 AD，
    查到后落库。这样上千在线用户只会对「首次出现」的账号各查一次 AD，
    之后的采集轮次直接复用缓存，不再打 LDAP。
    """
    if not user_name or u.display_name:
        return
    name = get_display_name(user_name)
    if name:
        u.display_name = name


def reconcile_snapshot(db: Session, snapshot_at: datetime, sessions: List[RawSession]):
    """对某次采集快照内的所有会话刷新统一用户视图。

    同时更新该用户最后在线时间、在线系统列表，并反查中文姓名。
    """
    rows = merge_duplicate_users(db, db.query(UnifiedUser).all())
    index = _UserIndex(rows)

    # 按用户聚合在线系统，最后统一写回
    user_to_systems: Dict[int, set] = {}
    for s in sessions:
        u = index.find_or_create(db, s.user_name, s.mac, s.ip)
        # 中文名优先用采集器直接带来的（AC show_name），否则 AD 反查
        if s.display_name and not u.display_name:
            u.display_name = s.display_name
        _ensure_display_name(db, u, s.user_name)
        u.last_seen_at = snapshot_at
        u.last_seen_system_id = s.system_id
        user_to_systems.setdefault(u.id, set()).add(s.system_id)

    for uid, sys_ids in user_to_systems.items():
        u = index.by_id.get(uid)
        if u is not None:
            u.online_systems = sorted(sys_ids)

    db.commit()
