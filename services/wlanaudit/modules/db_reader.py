# -*- coding: utf-8 -*-
"""
MySQL 数据读取模块
==================
从 aruba_global_users 表读取无线设备数据。
支持时间字段过滤（最近10分钟）或全表查询。
"""

import logging
from datetime import datetime, timedelta
from typing import List, Dict, Any

import pymysql

logger = logging.getLogger(__name__)
CYCLE_SNAPSHOT = None


class MySQLReader:
    """MySQL 无线设备数据读取器"""

    def __init__(self, db_config: dict):
        self.config = db_config
        self.fields = db_config["fields"]
        self.table = db_config["table"]

    def _connect(self):
        """建立数据库连接"""
        return pymysql.connect(
            host=self.config["host"],
            port=self.config["port"],
            user=self.config["user"],
            password=self.config["password"],
            database=self.config["database"],
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=10,
            read_timeout=15,
            write_timeout=15,
            init_command='SET SESSION TRANSACTION READ ONLY',
        )

    def _build_query(self) -> tuple:
        """
        构建查询SQL。
        支持：
        1. 时间字段过滤（最近N分钟）
        2. ESSID过滤（只查指定SSID，支持逗号分隔多个SSID）
        两个条件同时存在时用 AND 拼接。
        """
        field_list = ", ".join(self.fields.values())
        time_field = self.config.get("time_field", "").strip()
        recent_minutes = self.config.get("recent_minutes", 10)
        full_table_if_no_time = self.config.get("full_table_if_no_time_field", True)
        essid_filter = self.config.get("essid_filter", "").strip()

        # 额外查出 collected_at（去重需要按最新采集时间取记录）；若 time_field 为空则查全表也不影响
        select_fields = field_list
        if time_field and time_field not in self.fields.values():
            select_fields = f"{field_list}, `{time_field}`"

        sql = f"SELECT {select_fields} FROM `{self.table}`"
        where_clauses = []
        params = []

        # 时间条件
        if time_field:
            since = datetime.now() - timedelta(minutes=recent_minutes)
            where_clauses.append(f"`{time_field}` >= %s")
            params.append(since)
            logger.info(f"查询最近{recent_minutes}分钟数据，时间字段: {time_field}，起始: {since}")
        elif not full_table_if_no_time:
            raise ValueError("未配置 time_field 且 full_table_if_no_time_field=False，无法确定查询范围")

        # ESSID 条件（支持逗号分隔多个SSID，用IN语法）
        if essid_filter:
            essid_field = self.fields.get("essid", "essid")
            essid_list = [s.strip() for s in essid_filter.split(",") if s.strip()]
            if len(essid_list) == 1:
                where_clauses.append(f"`{essid_field}` = %s")
                params.append(essid_list[0])
                logger.info(f"SSID过滤: 只查 `{essid_field}` = '{essid_list[0]}'")
            else:
                placeholders = ", ".join(["%s"] * len(essid_list))
                where_clauses.append(f"`{essid_field}` IN ({placeholders})")
                params.extend(essid_list)
                logger.info(f"SSID过滤: 只查 `{essid_field}` IN {essid_list}")
        else:
            logger.info("无SSID过滤，查询全部SSID的设备")

        # 拼接 WHERE
        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)

        return sql, tuple(params)

    def fetch_snapshot(self):
        from source_gate import ReadOnlySource
        import runtime_config
        import config
        if config.SOURCE_CONFIG.get('mode') == 'controller_readonly':
            from controller_source import read_controller_snapshot
            self.last_snapshot = read_controller_snapshot(self.config, config.SOURCE_CONFIG, config.ARUBA_CONFIG)
        else:
            self.last_snapshot = ReadOnlySource(self.config, config.SOURCE_CONFIG, self._connect).read()
        return self.last_snapshot

    def fetch_devices(self) -> List[Dict[str, Any]]:
        self.last_snapshot = CYCLE_SNAPSHOT if CYCLE_SNAPSHOT is not None else self.fetch_snapshot()
        return self.last_snapshot.devices

    @staticmethod
    def _dedup_by_mac(devices: List[Dict[str, Any]], time_field: str) -> List[Dict[str, Any]]:
        """
        按 MAC 去重（策略A）：同一 MAC 只保留一条记录。
        优先保留 collected_at 最新的那一行；无 MAC 或 MAC 为空的记录原样保留
        （无法用 MAC 归并，避免误删）。时间相同时保留先出现的。
        """
        by_mac = {}
        no_mac = []
        for d in devices:
            mac = d.get("mac") or ""
            if not mac:
                no_mac.append(d)
                continue
            existing = by_mac.get(mac)
            if existing is None:
                by_mac[mac] = d
                continue
            # 比较 collected_at：保留更新的
            try:
                new_t = d.get(time_field) or d.get("collected_at")
                old_t = existing.get(time_field) or existing.get("collected_at")
                if new_t is not None and (old_t is None or new_t > old_t):
                    by_mac[mac] = d
            except TypeError:
                # 时间字段不可比时，保留先出现的一条，不做替换
                pass
        result = list(by_mac.values()) + no_mac
        return result

    @staticmethod
    def _normalize_mac(mac: str) -> str:
        """MAC地址统一为大写、冒号分隔格式，如 AA:BB:CC:DD:EE:FF"""
        mac = mac.strip().upper().replace("-", ":").replace(".", "").replace(" ", "")
        if len(mac) == 12 and ":" not in mac:
            # 纯16进制格式 AAABBCCDDEEFF -> AA:BB:CC:DD:EE:FF
            mac = ":".join(mac[i:i + 2] for i in range(0, 12, 2))
        return mac


if __name__ == "__main__":
    # 自测
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from config import DB_CONFIG
    logging.basicConfig(level=logging.INFO)
    reader = MySQLReader(DB_CONFIG)
    try:
        data = reader.fetch_devices()
        print(f"读取到 {len(data)} 台设备")
        for d in data[:5]:
            print(d)
    except Exception as e:
        print(f"读取失败（预期：内网不可达）: {e}")

