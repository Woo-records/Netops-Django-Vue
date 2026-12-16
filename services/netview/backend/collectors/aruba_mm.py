"""Aruba 无线采集器 —— 读公司 MySQL 的 aruba_global_users 表。

数据来源（已实测确认）：
    MySQL（连接信息见 ARUBA_DB_* 环境变量），默认库 sys、表 aruba_global_users
    字段：ip / mac / name / ap_name / essid / device_type / collected_at
    该表由 aruba_user_monitor.py（SSH 采集 Aruba 控制器）每 10 分钟写入，
    保留最近 3 次采集快照（KEEP_RUNS=3）。

本采集器直接读「最新一次采集快照」的数据，不做 SSH，只取指定 ESSID
（员工无线 BYOD），其余 SSID（guest/iot/SH/yw）不计入"无线"视图。

配置（可用环境变量或 config 覆盖）：
    ARUBA_DB_HOST / ARUBA_DB_PORT / ARUBA_DB_USER / ARUBA_DB_PASSWORD
    ARUBA_DB_NAME（默认 sys）/ ARUBA_DB_TABLE（默认 aruba_global_users）
    essid_filter（默认 Corp-WiFi，可通过 System.extra 覆盖）
"""
from __future__ import annotations

from typing import Any, List, Optional

from .base import BaseCollector, OnlineUser, normalize_mac


class ArubaMMCollector(BaseCollector):
    SYSTEM_TYPE = "aruba_mm"

    DEFAULT_ESSID = "Corp-WiFi"

    def _cfg(self, key: str, default=None):
        return (self.extra or {}).get(key, default)

    def _db_params(self) -> dict:
        """优先 System.extra 里的 aruba_db 配置，否则回退到全局 config。"""
        from ..config import settings
        extra = self.extra or {}
        db = extra.get("aruba_db") or {}
        return {
            "host": db.get("host") or settings.ARUBA_DB_HOST,
            "port": int(db.get("port") or settings.ARUBA_DB_PORT),
            "user": db.get("user") or settings.ARUBA_DB_USER,
            "password": db.get("password") or settings.ARUBA_DB_PASSWORD,
            "database": db.get("database") or settings.ARUBA_DB_NAME,
            "table": db.get("table") or settings.ARUBA_DB_TABLE,
        }

    def _fetch_rows(self) -> List[dict]:
        import pymysql

        p = self._db_params()
        table = p["table"]
        essid = self._cfg("essid_filter", self.DEFAULT_ESSID)

        conn = pymysql.connect(
            host=p["host"], port=p["port"], user=p["user"], password=p["password"],
            database=p["database"], charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor, connect_timeout=10,
        )
        try:
            with conn.cursor() as cur:
                # 最新一次采集快照时间
                cur.execute(f"SELECT MAX(collected_at) AS ts FROM `{table}`")
                row = cur.fetchone()
                latest = row["ts"] if row else None
                if not latest:
                    return []
                # 拉最新快照 + 过滤 essid
                cur.execute(
                    f"SELECT ip, mac, name, ap_name, essid, device_type, collected_at "
                    f"FROM `{table}` WHERE collected_at = %s AND essid = %s",
                    (latest, essid),
                )
                return cur.fetchall()
        finally:
            conn.close()

    def fetch_online_users(self) -> List[OnlineUser]:
        rows = self._fetch_rows()
        users: List[OnlineUser] = []
        for r in rows:
            name = str(r.get("name") or "")
            # 去 AD 域前缀（DOMAIN\xxx -> xxx）
            if "\\" in name:
                name = name.split("\\")[-1]
            mac = normalize_mac(r.get("mac"))
            users.append(OnlineUser(
                session_id=f"aruba:{mac or r.get('ip')}",
                user_name=name,
                ip=r.get("ip"),
                mac=mac,
                device=r.get("device_type"),
                network_type="wireless",
                login_at=None,  # aruba 表无登录时间，仅采集时间
                duration_seconds=None,
                traffic_in_bytes=None,
                traffic_out_bytes=None,
                # 注意：不能直接 **r，因为 pymysql 返回的 collected_at 是 datetime
                # 对象，会污染 JSON 序列化。这里显式转成字符串。
                raw={"ap_name": r.get("ap_name"), "essid": r.get("essid"),
                     "collected_at": str(r.get("collected_at") or ""),
                     "device_type": r.get("device_type")},
            ))
        return users
