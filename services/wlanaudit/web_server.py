# -*- coding: utf-8 -*-
"""
报告查看前端（内网使用）
========================
零额外依赖（Python标准库实现），提供：
- 口令登录（会话Cookie，HttpOnly+SameSite=Strict，失败锁定）
- 日历选日期 -> 列出当天报告 -> HTML/PDF在线预览 / 下载
安全设计：
- 文件名必须完全匹配 report_YYYYMMDD_HHMMSS.(html|pdf|csv) 白名单正则，
  从根上杜绝目录穿越（不接受任何用户输入的路径）
- 端口扫描/命令执行面极小：subprocess 只用于固定的「采集脚本 + 审计脚本」两条命令
  （路径写死在 config.COLLECT_CONFIG / 项目内 main.py），不接受任何用户输入参数
- 登录口令常数时间比较，失败N次锁定M分钟
- 安全响应头：nosniff / SAMEORIGIN / same-origin
- 建议仅绑定内网IP，或配合防火墙/安全组限制来源
启动： /opt/wireless_device_audit/venv/bin/python web_server.py
"""

import csv
import json
import logging
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
import sys
sys.path.insert(0, BASE_DIR)
import config

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("web")

WEB = config.WEB_CONFIG
REPORT_DIR = config.REPORT_DIR

from report_paths import FILE_RE, parse_report_name, report_path, open_report
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MIME = {"html": "text/html; charset=utf-8",
        "pdf": "application/pdf",
        "csv": "text/csv; charset=utf-8"}

# ---------------- 静态资源（pdf.js 本地托管，内网服务器不能访问 CDN） ----------------
STATIC_DIR = os.path.join(BASE_DIR, "static")
# 只允许 /static/ 下由 字母数字._- 组成的相对路径，且整串不得出现 ".."（杜绝穿越）
_STATIC_RE = re.compile(r"^/static/((?!.*\.\.)(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+)$")
STATIC_EXT = {".js": "application/javascript; charset=utf-8",
              ".mjs": "application/javascript; charset=utf-8",
              ".css": "text/css; charset=utf-8",
              ".json": "application/json; charset=utf-8",
              ".map": "application/json; charset=utf-8",
              ".txt": "text/plain; charset=utf-8",
              ".bcmap": "application/octet-stream",
              ".pfb": "application/octet-stream",
              ".ttf": "font/ttf", ".otf": "font/otf",
              ".woff": "font/woff", ".woff2": "font/woff2"}

# ---------------- 点位图（弱电图纸） ----------------
_BP_CFG = getattr(config, "BLUEPRINT_CONFIG", {}) or {}
BP_DIR = os.path.join(BASE_DIR, _BP_CFG.get("dir", os.path.join("output", "blueprints")))
BP_INDEX_FILE = os.path.join(config.OUTPUT_DIR, "blueprints.json")
BP_LAST_FILE = os.path.join(config.OUTPUT_DIR, "blueprints_last.json")
BP_LOCK = threading.Lock()
BP_MAX_BYTES = int(_BP_CFG.get("max_mb", 150)) * 1024 * 1024
# 允许的图纸类型：扩展名 -> MIME（服务端自行决定Content-Type，杜绝上传HTML造成XSS）
BP_ALLOWED = {"pdf": "application/pdf",
              "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
              "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp"}
# 落盘文件名由服务端生成（bp_ + 16位hex + 允许的扩展名），该正则同时用作读取时的白名单
BP_STORED_RE = re.compile(r"^bp_[0-9a-f]{16}\.(pdf|png|jpg|jpeg|gif|webp|bmp)$")
BP_MAGIC = {"pdf": (b"%PDF",),
            "png": (b"\x89PNG\r\n\x1a\n",),
            "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",),
            "gif": (b"GIF87a", b"GIF89a"),
            "webp": (b"RIFF",), "bmp": (b"BM",)}

SESSIONS = {}   # token -> expire_ts
FAILS = {}      # ip -> [fail_count, lock_until_ts]
LOCK = threading.Lock()

# ---------------- Manual and scheduled audits share one persistent lifecycle ----------------
from lifecycle import get_runner
LOG_DIR = config.LOG_DIR


# ---------------- 黑名单缓存与同步 ----------------
BL_CACHE_FILE = os.path.join(config.OUTPUT_DIR, "blacklist_cache.json")
BL_SYNC_LOCK = threading.Lock()


def _block_cfg() -> dict:
    """拉黑/解除使用的控制器配置"""
    c = dict(config.ARUBA_CONFIG)
    c["host"] = c.get("block_host") or c.get("host")
    return c


def _query_cfg() -> dict:
    """黑名单查询使用的控制器配置"""
    c = dict(config.ARUBA_CONFIG)
    c["host"] = c.get("query_host") or c.get("host")
    return c


def load_bl_cache():
    try:
        with open(BL_CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_bl_cache(items: list):
    os.makedirs(os.path.dirname(BL_CACHE_FILE), exist_ok=True)
    with open(BL_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump({"synced_at": time.time(), "items": items}, f, ensure_ascii=False)


def sync_blacklist():
    """实时同步查询控制器的黑名单并写入缓存，返回(items, synced_at)"""
    with BL_SYNC_LOCK:
        from modules.aruba_blocker import ArubaBlocker
        with ArubaBlocker(_query_cfg()) as ab:
            items = ab.get_blacklist()
        save_bl_cache(items)
        return items, time.time()


def _async_sync():
    try:
        items, _ = sync_blacklist()
        logger.info("黑名单后台同步完成: %d 条", len(items))
    except Exception as e:
        logger.warning("黑名单后台同步失败: %s", e)


def bl_daily_sync_loop():
    """每日自动同步一次黑名单（服务启动时先同步一轮）"""
    while True:
        _async_sync()
        time.sleep(86400)


# ---------------- 拉黑备注（本平台拉黑的设备关联用户名等） ----------------
# 控制器API不支持备注，本地存 {mac小写: {"user":..,"ip":..,"time":..}}，查询时按MAC合并
BL_NOTES_FILE = os.path.join(config.OUTPUT_DIR, "blacklist_notes.json")


def load_bl_notes() -> dict:
    try:
        with open(BL_NOTES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_bl_notes(notes: dict):
    os.makedirs(os.path.dirname(BL_NOTES_FILE), exist_ok=True)
    with open(BL_NOTES_FILE, "w", encoding="utf-8") as f:
        json.dump(notes, f, ensure_ascii=False, indent=1)


def merge_bl_notes(items: list) -> list:
    """把本地备注合并进黑名单条目（MAC统一小写比对）"""
    notes = load_bl_notes()
    for it in items:
        note = notes.get(str(it.get("mac", "")).lower())
        it["note"] = note or None
    return items


# ---------------- 白名单（风险报告豁免） ----------------
# 命中白名单的设备/用户名在首页风险报告里不再显示。两种类型：
#   user —— 按归一化用户名匹配；mac —— 按 MAC（小写、分隔符等价）匹配
WL_CONFIG = getattr(config, "WHITELIST_CONFIG", {}) or {}
WL_ENABLED = bool(WL_CONFIG.get("enabled", True))
WL_MAX = max(1, int(WL_CONFIG.get("max_entries", 5000) or 5000))
WL_FILE = os.path.join(config.OUTPUT_DIR, "whitelist.json")
WL_LOCK = threading.Lock()


def load_whitelist() -> list:
    """读取白名单，返回 [{"type":"user|mac","value":"...","time":"YYYY-MM-DD HH:MM"}...]"""
    try:
        with open(WL_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_whitelist(items: list):
    os.makedirs(os.path.dirname(WL_FILE), exist_ok=True)
    with open(WL_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)


def _wl_key(typ: str, value: str) -> str:
    """白名单条目的唯一键。user 用归一化用户名；mac 用小写、去分隔符。"""
    if typ == "user":
        return "u:" + norm_user(value)
    return "m:" + norm_mac_key(value)


def norm_mac_key(mac: str) -> str:
    """MAC 归一化为 12 位小写十六进制（去 - : 分隔符），非法返回原样（不抛错）。"""
    s = "".join(ch for ch in (mac or "").lower() if ch in "0123456789abcdef")
    return s if len(s) == 12 else (mac or "").lower()


def whitelist_set() -> dict:
    """白名单命中集合：{"u:normuser", "m:mac12hex"}，用于 O(1) 过滤。"""
    s = set()
    for it in load_whitelist():
        t = str(it.get("type", "")).strip().lower()
        v = str(it.get("value", "") or "").strip()
        if not v:
            continue
        if t == "user":
            s.add("u:" + norm_user(v))
        elif t == "mac":
            k = norm_mac_key(v)
            if len(k) == 12:
                s.add("m:" + k)
    return s


def filter_whitelisted(items: list) -> list:
    """过滤掉命中白名单的风险设备。匹配：用户名归一化 / MAC 小写去分隔符。"""
    if not WL_ENABLED or not items:
        return items
    wl = whitelist_set()
    if not wl:
        return items
    kept = []
    for it in items:
        name = norm_user(it.get("name") or "")
        mac = norm_mac_key(it.get("mac") or "")
        if name and ("u:" + name) in wl:
            continue
        if len(mac) == 12 and ("m:" + mac) in wl:
            continue
        kept.append(it)
    return kept


# ---------------- 操作日志（登录 / 手动执行 / 拉黑 / 解除拉黑） ----------------
OPLOG_FILE = os.path.join(config.OUTPUT_DIR, "oplog.json")
OPLOG_LOCK = threading.Lock()
OPLOG_MAX = 2000  # 最多保留条数（防文件无限膨胀）


def write_oplog(kind: str, ip: str = "", detail: str = "", ok: bool = True):
    """追加一条操作日志。kind: login_ok / login_fail / run / block / unblock"""
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind,
             "ip": ip, "detail": str(detail)[:200], "ok": bool(ok)}
    with OPLOG_LOCK:
        try:
            with open(OPLOG_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                data = []
        except Exception:
            data = []
        data.append(entry)
        if len(data) > OPLOG_MAX:
            data = data[-OPLOG_MAX:]
        try:
            os.makedirs(os.path.dirname(OPLOG_FILE), exist_ok=True)
            with open(OPLOG_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception as e:
            logger.warning("操作日志写入失败: %s", e)


def load_oplog(limit: int = 200) -> list:
    """读取操作日志，最新的在前"""
    try:
        with open(OPLOG_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return list(reversed(data))[:max(1, min(int(limit), OPLOG_MAX))]


# ---------------- 会话与鉴权 ----------------
def create_session() -> str:
    token = secrets.token_urlsafe(32)
    expire = time.time() + WEB.get("session_hours", 12) * 3600
    with LOCK:
        SESSIONS[token] = expire
        now = time.time()
        for t in [t for t, exp in SESSIONS.items() if exp < now]:
            SESSIONS.pop(t, None)
    return token


def check_session(token: str) -> bool:
    if not token:
        return False
    with LOCK:
        expire = SESSIONS.get(token)
        if not expire or expire < time.time():
            SESSIONS.pop(token, None)
            return False
    return True


def destroy_session(token: str):
    with LOCK:
        SESSIONS.pop(token, None)


def check_login_allowed(ip: str) -> (bool, str):
    limit = WEB.get("max_login_failures", 5)
    lockout = WEB.get("lockout_minutes", 15) * 60
    now = time.time()
    with LOCK:
        fails, lock_until = FAILS.get(ip, [0, 0])
        if now < lock_until:
            return False, f"失败次数过多，请{int((lock_until - now) // 60) + 1}分钟后再试"
        return True, ""


def record_login_fail(ip: str):
    limit = WEB.get("max_login_failures", 5)
    lockout = WEB.get("lockout_minutes", 15) * 60
    with LOCK:
        fails, _ = FAILS.get(ip, [0, 0])
        fails += 1
        lock_until = time.time() + lockout if fails >= limit else 0
        FAILS[ip] = [fails, lock_until]


def record_login_ok(ip: str):
    with LOCK:
        FAILS.pop(ip, None)


# ---------------- 报告扫描 ----------------
def _is_report_file(name):
    try:
        report_path(REPORT_DIR, name)
        return True
    except (ValueError, OSError):
        return False


def list_dates() -> list:
    dates = set()
    try:
        for name in os.listdir(REPORT_DIR):
            m = parse_report_name(name)
            if m and _is_report_file(name):
                d = m.group(1)
                dates.add(f"{d[:4]}-{d[4:6]}-{d[6:]}")
    except FileNotFoundError:
        logger.debug("忽略非关键异常", exc_info=True)
    return sorted(dates, reverse=True)


def list_reports(date_str: str) -> list:
    if not DATE_RE.match(date_str):
        return []
    date8 = date_str.replace("-", "")
    items = []
    try:
        for name in os.listdir(REPORT_DIR):
            m = parse_report_name(name)
            if m and m.group(1) == date8 and _is_report_file(name):
                items.append({
                    "file": name,
                    "time": f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]} {m.group(2)[:2]}:{m.group(2)[2:4]}:{m.group(2)[4:]}",
                    "ext": m.group(3),
                    "size": os.path.getsize(os.path.join(REPORT_DIR, name)),
                })
    except FileNotFoundError:
        logger.debug("忽略非关键异常", exc_info=True)
    items.sort(key=lambda x: x["file"], reverse=True)
    return items


def latest_risky() -> dict:
    """解析最新CSV报告，提取风险设备明细（critical=高危 / high=中高 / medium=中）"""
    LEVELS = ("critical", "high", "medium")
    try:
        csvs = sorted([n for n in os.listdir(REPORT_DIR)
                       if parse_report_name(n) and _is_report_file(n) and n.endswith(".csv")], reverse=True)
    except FileNotFoundError:
        csvs = []
    if not csvs:
        return {"report": "", "scan_time": "", "items": []}
    items, scan_time = [], []
    try:
        with open(os.path.join(REPORT_DIR, csvs[0]), encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        idx = next((i for i, r in enumerate(rows) if r and r[0] == "## 非授权设备明细"), None)
        st = next((r[1] for r in rows[:8] if len(r) > 1 and r[0] == "# 扫描时间"), "")
        scan_time = st
        if idx is not None:
            header = rows[idx + 1]
            col = {name: i for i, name in enumerate(header)}
            for r in rows[idx + 2:]:
                if not r or r[0].startswith("#"):
                    break
                g = lambda name: r[col[name]] if col.get(name, -1) < len(r) else ""
                if g("风险等级") not in LEVELS:
                    continue
                items.append({"ip": g("IP"), "mac": g("MAC"), "name": g("设备名"),
                              "terminal": g("终端类型"), "os": g("识别OS"),
                              "confidence": g("置信度"), "chain": g("判定证据链"),
                              "risk_level": g("风险等级"), "risk_label": g("风险标签")})
    except Exception as e:
        logger.error("解析最新CSV失败: %s", e)
        return {"report": csvs[0], "scan_time": scan_time, "items": [], "error": str(e)}
    attach_user_counts(items)
    wl_before = len(items)
    items = filter_whitelisted(items)
    return {"report": csvs[0], "scan_time": scan_time, "items": items,
            "ud": ud_stats(), "whitelisted_hidden": wl_before - len(items)}


# ---------------- 风险设备「设备数量」：按用户名归并统计 ----------------
# 数据源就是扫描用的那张 MySQL 表：取统计窗口内所有行的 (ip, mac, name, device_type)，
# 按"归一化用户名"归并，MAC 去重后就是该用户名下的设备台数（含明细，供弹窗展示）。
_UD_CFG = getattr(config, "USER_DEVICE_CONFIG", {}) or {}
UD_ENABLED = bool(_UD_CFG.get("enabled", True))
UD_MINUTES = max(1, int(_UD_CFG.get("recent_minutes", 60) or 60))
# 兜底窗口：默认窗口内一行都没有（夜间/周末采集没跑）时改用这个窗口，避免整列显示 0
UD_FALLBACK = max(0, int(_UD_CFG.get("fallback_minutes", 4320) or 0))
# 没配就跟着扫描口径走（DB_CONFIG.essid_filter），避免线上漏配时把访客/IoT 也算进来
UD_ESSID = str(_UD_CFG.get("essid_filter", config.DB_CONFIG.get("essid_filter", "")) or "").strip()
UD_CACHE_TTL = max(0, int(_UD_CFG.get("cache_seconds", 120) or 0))
_UD_LOCK = threading.Lock()
_UD_CACHE = {"at": 0.0, "valid_until": 0.0, "index": None, "err": "", "rows": 0, "used_minutes": UD_MINUTES}
_UD_BUILDING = [False]
_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def norm_user(name: str) -> str:
    """用户名归一化，用于把同一个人的多种写法合并成一把 key。

    DOMAIN\\user / domain.com\\user / user@domain.com / User -> user
    """
    s = (name or "").strip()
    if "\\" in s:                      # DOMAIN\user
        s = s.rsplit("\\", 1)[-1]
    if "/" in s:                       # DOMAIN/user
        s = s.rsplit("/", 1)[-1]
    if "@" in s:                       # user@domain
        s = s.split("@", 1)[0]
    return s.strip().lower()


def _ip_key(ip: str):
    try:
        return tuple(int(p) for p in (ip or "").split("."))
    except ValueError:
        return (999, 999, 999, 999)


def _fetch_user_rows(minutes=None) -> list:
    from modules.db_reader import MySQLReader
    try:
        snapshot = MySQLReader(config.DB_CONFIG).fetch_snapshot()
    except Exception:
        raise RuntimeError("源数据缺失、过期或只读查询失败") from None
    with _UD_LOCK:
        _UD_CACHE['valid_until'] = snapshot.public['source_epoch'] + min(600, int(config.SOURCE_CONFIG.get('max_age_seconds', 600)))
    tf = config.DB_CONFIG["time_field"]
    return [dict(device, seen_at=device.get(tf)) for device in snapshot.devices]


def _build_user_index(minutes=None):
    """返回 (index, 行数)。index = {归一化用户名: {"name": 展示名, "seen": 最后在线, "items": [设备]}}"""
    rows = _fetch_user_rows(minutes)
    idx = {}
    for r in rows:
        key = norm_user(r.get("name"))
        mac = str(r.get("mac") or "").strip().upper()
        if not key or not mac:          # 空用户名/设备名（如 iPhone、RedmiNote8）不参与用户统计
            continue
        raw = str(r.get("name") or "").strip()
        seen = r.get("seen_at")
        ent = idx.get(key)
        if ent is None:
            ent = idx[key] = {"name": raw, "seen": None, "devices": {}}
        if ent["seen"] is None or (seen is not None and seen >= ent["seen"]):
            ent["seen"], ent["name"] = seen, raw      # 展示名取最近一次出现的原始写法
        old = ent["devices"].get(mac)
        if old is None or (seen is not None and (old["seen"] is None or seen >= old["seen"])):
            ent["devices"][mac] = {"ip": str(r.get("ip") or ""), "name": raw, "mac": mac,
                                   "device_type": str(r.get("device_type") or ""),
                                   "seen": seen}
    out = {}
    for key, ent in idx.items():
        items = sorted(ent["devices"].values(), key=lambda d: (_ip_key(d["ip"]), d["mac"]))
        for d in items:
            d["seen"] = d["seen"].strftime("%Y-%m-%d %H:%M:%S") if d["seen"] else ""
        out[key] = {"name": ent["name"], "seen": items[0]["seen"] if items else "", "items": items}
    return out, len(rows)


def user_index(force: bool = False):
    """仅在源仍新鲜时复用缓存；查询失败或过期立即清空设备统计。

    已验证的零设备可返回空索引；不扩大时间窗口或把历史设备当成当前设备。
    """
    if not UD_ENABLED:
        return {}, ""
    now = time.time()
    with _UD_LOCK:
        cached, err = _UD_CACHE["index"], _UD_CACHE["err"]
        if err and not force and now - _UD_CACHE['at'] < min(30, UD_CACHE_TTL):
            return {}, err
        fresh = (cached is not None and now - _UD_CACHE["at"] < UD_CACHE_TTL
                 and now <= _UD_CACHE.get('valid_until', 0))
        if fresh and not force:
            return cached, err
        if _UD_BUILDING[0]:
            return (cached or {}, err) if fresh else ({}, '正在校验源数据')
        _UD_BUILDING[0] = True
    try:
        idx, rows = _build_user_index(UD_MINUTES)
        used = UD_MINUTES
        if rows == 0 and UD_FALLBACK > UD_MINUTES:
            logger.info("设备数量：近 %d 分钟无数据，放宽到近 %d 分钟重查", UD_MINUTES, UD_FALLBACK)
            idx, rows = _build_user_index(UD_FALLBACK)
            used = UD_FALLBACK
        with _UD_LOCK:
            _UD_CACHE.update(at=time.time(), index=idx, err="", rows=rows, used_minutes=used)
        return idx, ""
    except Exception as e:
        logger.warning("用户设备统计查询失败: %s", e)
        with _UD_LOCK:
            _UD_CACHE.update(index={}, rows=0, valid_until=0, err='源数据缺失、过期或只读查询失败', at=time.time())
            return {}, _UD_CACHE["err"]
    finally:
        _UD_BUILDING[0] = False


def invalidate_user_index():
    """让下次统计重新查库（手动审计跑完、库里刚被采集脚本刷新后必须调一次，
    否则前端拿的是跑之前那份缓存 —— 采集前窗口往往是空的，整列就显示 0）"""
    with _UD_LOCK:
        _UD_CACHE["at"] = 0.0
        _UD_CACHE["err"] = ""


def ud_stats() -> dict:
    """设备数量统计的自述信息，给前端解释"为什么这一列是 0 或 -" """
    with _UD_LOCK:
        c = dict(_UD_CACHE)
    used = int(c.get("used_minutes") or UD_MINUTES)
    return {"enabled": UD_ENABLED, "minutes": UD_MINUTES, "used_minutes": used,
            "fallback": used != UD_MINUTES, "rows": int(c.get("rows") or 0),
            "essid": UD_ESSID, "err": c.get("err") or "", "synced_at": int(c.get("at") or 0)}


def user_devices_for(name: str):
    """按原始用户名（任意写法）查该用户名下的设备：返回 (归一化key, 设备列表)"""
    key = norm_user(name)
    if not key:
        return "", []
    idx, _err = user_index()
    ent = idx.get(key)
    return key, list(ent["items"]) if ent else []


def attach_user_counts(items: list):
    """给风险设备明细补 user_count：正整数=该用户名下设备台数，0=库里没这个用户名，-1=查询失败"""
    if not UD_ENABLED:
        for it in items:
            it["user_count"] = None
        return items
    idx, err = user_index()      # 明细为空也建一次索引，前端 meta 才能显示真实统计口径
    for it in items:
        key = norm_user(it.get("name"))
        if not key:
            it["user_count"] = 0
        elif idx:
            ent = idx.get(key)
            it["user_count"] = len(ent["items"]) if ent else 0
        else:
            it["user_count"] = -1 if err else 0
    return items


# ---------------- 点位图（弱电图纸）存储 ----------------
def _bp_dir():
    os.makedirs(BP_DIR, exist_ok=True)
    return BP_DIR


def _bp_path(stored: str) -> str:
    """图纸真实路径（只接受服务端生成的文件名，双保险再校验realpath）"""
    if not BP_STORED_RE.match(stored or ""):
        return ""
    path = os.path.join(BP_DIR, stored)
    if not os.path.realpath(path).startswith(os.path.realpath(BP_DIR) + os.sep):
        return ""
    return path


def load_bp_index() -> list:
    try:
        with open(BP_INDEX_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (FileNotFoundError, ValueError):
        return []


def save_bp_index(items: list):
    with BP_LOCK:
        os.makedirs(os.path.dirname(BP_INDEX_FILE), exist_ok=True)
        tmp = BP_INDEX_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, BP_INDEX_FILE)


def bp_list() -> dict:
    """图纸列表（按上传时间倒序）+ 楼层标签集合 + 最后浏览的图纸"""
    items = [it for it in load_bp_index() if _bp_path(it.get("stored", ""))]
    items.sort(key=lambda x: x.get("uploaded_at", 0), reverse=True)
    tags = []
    for it in items:
        t = (it.get("tag") or "").strip()
        if t and t not in tags:
            tags.append(t)
    return {"ok": True, "items": items, "tags": tags, "last": bp_get_last()}


def bp_get_last() -> str:
    try:
        with open(BP_LAST_FILE, encoding="utf-8") as f:
            return (json.load(f) or {}).get("stored", "")
    except (FileNotFoundError, ValueError):
        return ""


def bp_set_last(stored: str):
    try:
        with BP_LOCK:
            os.makedirs(os.path.dirname(BP_LAST_FILE), exist_ok=True)
            with open(BP_LAST_FILE, "w", encoding="utf-8") as f:
                json.dump({"stored": stored, "at": int(time.time())}, f)
    except OSError as e:
        logger.warning("记录最后浏览图纸失败: %s", e)


def bp_magic_ok(data: bytes, ext: str) -> bool:
    """按文件头校验类型，防止改扩展名上传非图纸文件"""
    for sig in BP_MAGIC.get(ext, ()):
        if data.startswith(sig):
            if ext == "webp":
                return data[8:12] == b"WEBP"
            return True
    return False


def parse_multipart(body: bytes, content_type: str):
    """极简 multipart/form-data 解析：返回 (普通字段dict, 文件dict)"""
    m = re.search(r'boundary="?([^";,]+)"?', content_type or "")
    if not m:
        return {}, {}
    boundary = b"--" + m.group(1).strip().encode("latin-1")
    fields, files = {}, {}
    for chunk in body.split(boundary):
        if not chunk or chunk in (b"\r\n", b"--", b"--\r\n"):
            continue
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        sep = chunk.find(b"\r\n\r\n")
        if sep < 0:
            continue
        head = chunk[:sep].decode("utf-8", "replace")
        data = chunk[sep + 4:]
        if data.endswith(b"\r\n"):
            data = data[:-2]
        name_m = re.search(r'name="([^"]*)"', head)
        if not name_m:
            continue
        fname_m = re.search(r'filename="([^"]*)"', head)
        if fname_m:
            files[name_m.group(1)] = {"filename": fname_m.group(1), "data": data}
        else:
            fields[name_m.group(1)] = data.decode("utf-8", "replace")
    return fields, files


# ---------------- 前端页面 ----------------
PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>无线设备审计报告平台</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","Segoe UI",sans-serif;background:#f5f7fa;color:#2c3e50;min-height:100vh}
.banner{background:linear-gradient(135deg,#1a1a2e,#16213e);color:#fff;padding:16px 28px;display:flex;justify-content:space-between;align-items:center}
.banner h1{font-size:17px;font-weight:600}
.banner span{color:#9aa3b5;font-size:13px;cursor:pointer}
.nav{display:flex;gap:4px}
.nav .tab{color:#9aa3b5;font-size:14px;cursor:pointer;padding:6px 16px;border-radius:6px 6px 0 0}
.nav .tab:hover{color:#dfe5f3}
.nav .tab.active{color:#fff;background:rgba(74,108,247,.25);font-weight:600}
.mono{font-family:Consolas,monospace}
.wrap{max-width:1100px;margin:22px auto;padding:0 16px}
body.bpwide .wrap{max-width:none;margin:12px 10px;padding:0}
.card{background:#fff;border-radius:8px;padding:18px 20px;margin-bottom:16px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.card h3{font-size:15px;margin-bottom:10px}
input[type=date],input[type=password],input[type=text]{padding:8px 10px;border:1px solid #d5d9e2;border-radius:6px;font-size:14px}
button{padding:8px 16px;border:0;border-radius:6px;background:#4a6cf7;color:#fff;font-size:13px;cursor:pointer}
button.ghost{background:#eef1f7;color:#2c3e50;margin-left:8px}
table{width:100%;border-collapse:collapse;font-size:13px}
th{background:#eef1f7;padding:9px;text-align:left;border:1px solid #d5d9e2}
td{padding:8px 9px;border:1px solid #e9ecef}
.btn{text-decoration:none;padding:5px 12px;border-radius:5px;font-size:12px;margin-right:6px;cursor:pointer;display:inline-block}
.prev{background:#4a6cf7;color:#fff}.dl{background:#11998e;color:#fff}
#modal{display:none;position:fixed;inset:0;background:rgba(10,15,30,.55);z-index:10}
#modal .inner{position:absolute;top:3.5%;left:50%;transform:translateX(-50%);width:93%;height:91%;background:#fff;border-radius:8px;display:flex;flex-direction:column;overflow:hidden}
#modal iframe{flex:1;border:0}
#modal .bar{padding:8px 14px;display:flex;justify-content:space-between;align-items:center;background:#eef1f7}
.err{color:#dc3545;font-size:13px;margin-top:8px;display:none}
.muted{color:#8a8f99;font-size:13px}
.chips span{display:inline-block;background:#eef1f7;border-radius:14px;padding:4px 12px;margin:5px 6px 0 0;font-size:12px;cursor:pointer}
.chips span:hover{background:#dfe5f3}
button.danger{background:#dc3545;border:1px solid #dc3545}
button.danger:disabled{background:#eaa6ad;cursor:not-allowed}
button.outline-danger{background:#fff;color:#dc3545;border:1px solid #dc3545}
button.outline-danger:disabled{color:#eaa6ad;border-color:#eaa6ad;cursor:not-allowed}
button.outline{background:#fff;color:#4a6cf7;border:1px solid #4a6cf7}
button.outline:disabled{color:#a9bcf7;border-color:#a9bcf7;cursor:not-allowed}
button:disabled{opacity:.6;cursor:not-allowed}
.toolbar{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-top:12px;padding-top:10px;border-top:1px solid #eef1f7}
.toolbar .gap{flex:1}
#bmodal{display:none;position:fixed;inset:0;background:rgba(10,15,30,.55);z-index:11}
#bmodal .box{position:absolute;top:26%;left:50%;transform:translateX(-50%);width:420px;background:#fff;border-radius:10px;padding:20px 22px;box-shadow:0 8px 30px rgba(0,0,0,.28)}
#bmodal h3{font-size:15px;margin-bottom:4px;color:#dc3545}
#bmodal .tip{font-size:12px;color:#8a8f99;margin-bottom:6px}
#bmodal label{display:block;font-size:12px;color:#5a6270;margin:12px 0 4px}
#bmodal input{width:100%}
#bmodal .ops{display:flex;justify-content:flex-end;gap:8px;margin-top:18px}
#bmodal .ops button{min-width:84px}
/* ---- 点位图 ---- */
.bphead{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.bphead h3{margin:0}
.bplist{max-height:200px;overflow:auto;margin-top:10px}
.bplist.hide{display:none}
.bplist tr.sel{background:#eaf0ff}
.bpcount{background:#eef1f7;border-radius:10px;padding:1px 8px;font-size:12px;color:#5a6270;font-weight:600}
/* 页面级滚动后工具条会跟着图纸滚走，钉在顶部保证放大/翻页按钮随时在手边 */
.bptool{display:flex;align-items:center;gap:6px;flex-wrap:wrap;position:sticky;top:0;z-index:3;background:#fff;padding:8px 0 6px;margin-bottom:6px}
.bptool select{max-width:300px;padding:7px 8px;border:1px solid #d5d9e2;border-radius:6px;font-size:13px}
.bptool .gap{flex:1}
.bptool .grp{display:inline-flex;align-items:center;gap:6px}
.bptool .ghost{margin-left:0}
/* 图纸区=「内容多高，卡片就多高」：不设固定高度、不做内部滚动，
   滚动条交给浏览器自己的页面滚动去出——滚轮、拖动页面滚动条、Home/End
   都能到图纸底部，不会再被内层滚动容器把滚轮吃掉。
   只有全屏时页面滚不动，才让 stage 自己成为滚动容器。 */
.bpstage{position:relative;min-height:380px;background:#e9edf5;border:1px solid #dfe5f3;border-radius:6px;overflow:visible}
.bpstage:fullscreen{height:100vh!important;overflow:auto;border-radius:0;border:0}
.bpstage.drag{outline:3px dashed #4a6cf7;outline-offset:-8px;background:#e2e9fb}
/* 垫层：内容比图纸区小时用 flex 居中；内容更大时垫层被撑开、图纸区跟着长高，
   于是页面自然出现滚动条（flex 居中不会裁掉溢出的左上角） */
#bppad{min-width:100%;min-height:380px;box-sizing:border-box;padding:14px;display:flex;align-items:center;justify-content:center}
.bpstage img,.bpstage canvas{max-width:none;max-height:none;flex:none;display:block;background:#fff;box-shadow:0 2px 12px rgba(0,0,0,.16);cursor:grab;user-select:none;-webkit-user-drag:none}
.bpstage.grabbing,.bpstage.grabbing img,.bpstage.grabbing canvas{cursor:grabbing}
.bpstage iframe{width:100%;height:100%;border:0;background:#fff;display:block}
.bpstage .ph{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);margin:0;color:#8a8f99;font-size:13px;text-align:center;line-height:2;padding:0 24px;pointer-events:none}
#bpmodal,#bpedit{display:none;position:fixed;inset:0;background:rgba(10,15,30,.55);z-index:12}
#bpmodal .box,#bpedit .box{position:absolute;top:14%;left:50%;transform:translateX(-50%);width:460px;background:#fff;border-radius:10px;padding:20px 22px;box-shadow:0 8px 30px rgba(0,0,0,.28)}
#bpmodal h3,#bpedit h3{font-size:15px;margin-bottom:4px}
#bpmodal .tip,#bpedit .tip{font-size:12px;color:#8a8f99;margin-bottom:10px}
#bpmodal label,#bpedit label{display:block;font-size:12px;color:#5a6270;margin:12px 0 4px}
#bpmodal input[type=text],#bpedit input[type=text]{width:100%}
#bpmodal .dropzone{border:2px dashed #d5d9e2;border-radius:8px;padding:18px;text-align:center;font-size:13px;color:#8a8f99;cursor:pointer}
#bpmodal .dropzone.on{border-color:#4a6cf7;background:#f4f7ff;color:#4a6cf7}
#bpmodal .ops,#bpedit .ops{display:flex;justify-content:flex-end;gap:8px;margin-top:18px}
#bpmodal .ops button,#bpedit .ops button{min-width:84px}
#bpedit .chips{margin-top:2px}
#bpedit .chips span{background:#eef1f7}
#bpedit .chips span:hover{background:#dfe5f3}
/* 风险设备表：设备数量（可点数字看明细） */
.auc{color:#4a6cf7;font-weight:600;cursor:pointer;border-bottom:1px dashed #9db0f8;padding:0 1px}
.auc:hover{color:#2b4bd8;border-bottom-style:solid}
.ucz{color:#b0b6c0}
#udmodal{display:none;position:fixed;inset:0;background:rgba(10,15,30,.55);z-index:14}
#udmodal .box{position:absolute;top:12%;left:50%;transform:translateX(-50%);width:640px;max-width:94vw;max-height:76vh;
 background:#fff;border-radius:10px;padding:18px 20px;box-shadow:0 8px 30px rgba(0,0,0,.28);display:flex;flex-direction:column}
#udmodal .udhead{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
#udmodal h3{font-size:15px;margin-bottom:3px}
#udmodal .tip{font-size:12px;color:#8a8f99;margin-bottom:10px}
#udmodal .udx{color:#8a8f99;font-size:18px;line-height:1;cursor:pointer;padding:0 3px;border-radius:4px;user-select:none}
#udmodal .udx:hover{color:#2c3e50;background:#eef1f7}
#udmodal .udbody{overflow:auto;border-radius:6px}
#udmodal .udbody table{font-size:12.5px}
#udmodal .udbody th{position:sticky;top:0;background:#eef1f7}
#udmodal .udbody td{padding:6px 8px}
#wlmodal{display:none;position:fixed;inset:0;background:rgba(10,15,30,.55);z-index:13}
#wlmodal .box{position:absolute;top:24%;left:50%;transform:translateX(-50%);width:440px;background:#fff;border-radius:10px;padding:20px 22px;box-shadow:0 8px 30px rgba(0,0,0,.28)}
#wlmodal h3{font-size:15px;margin-bottom:4px}
#wlmodal .tip{font-size:12px;color:#8a8f99;margin-bottom:6px}
#wlmodal label{display:block;font-size:12px;color:#5a6270;margin:12px 0 4px}
#wlmodal input{width:100%}
#wlmodal .chips span{background:#eef1f7}
#wlmodal .chips span:hover{background:#dfe5f3}
#wlmodal .ops{display:flex;justify-content:flex-end;gap:8px;margin-top:18px}
#wlmodal .ops button{min-width:84px}
.bpbar{height:8px;background:#eef1f7;border-radius:5px;overflow:hidden;margin-top:10px;display:none}
.bpbar i{display:block;height:100%;width:0;background:#4a6cf7;transition:width .2s}
</style></head>
<body>
<div class="banner"><h1 style="margin-right:24px">无线设备审计平台</h1>
 <nav class="nav" id="nav" style="display:none">
  <span class="tab active" id="tab-vCritical" onclick="switchView('vCritical')">风险设备</span>
  <span class="tab" id="tab-vReports" onclick="switchView('vReports')">报告查询</span>
  <span class="tab" id="tab-vBl" onclick="switchView('vBl')">黑名单</span>
  <span class="tab" id="tab-vWl" onclick="switchView('vWl')">白名单</span>
  <span class="tab" id="tab-vOplog" onclick="switchView('vOplog')">操作日志</span>
  <span class="tab" id="tab-vBp" onclick="switchView('vBp')">点位图</span>
 </nav>
 <span id="logout" style="display:none" onclick="logout()">退出登录</span></div>
<div class="wrap">
 <div id="login" class="card" style="max-width:360px;margin:70px auto;display:none">
  <h3>登录</h3>
  <input type="password" id="pwd" placeholder="访问口令" style="width:100%" onkeydown="if(event.key=='Enter')login()">
  <div class="err" id="lerr"></div>
  <button style="margin-top:14px;width:100%" onclick="login()">登 录</button>
 </div>
 <div id="app" style="display:none">
  <div id="vCritical" class="view">
   <div class="card">
    <h3>最近报告 · 风险设备明细（高危 / 中高 / 中）</h3>
    <p class="muted" id="cmeta"></p>
    <div id="cbody"></div>
    <p class="muted" id="cempty" style="display:none;margin-top:8px">最近报告无风险设备</p>
   </div>
  </div>
  <div id="vReports" class="view" style="display:none">
  <div class="card">
   <h3>选择日期</h3>
   <input type="date" id="date" onchange="loadReports()">
   <button class="ghost" onclick="loadDates()">刷新可用日期</button>
   <div class="chips" id="chips"></div>
   <div class="toolbar">
    <button id="runbtn" onclick="runAudit()">立即执行审计</button>
    <span class="muted" id="runhint">手动触发一次完整审计：先采集无线数据（约20秒），完成后自动执行审计并刷新列表（不发邮件），60秒内仅允许触发一次</span>
    <span class="gap"></span>
    <button class="danger" id="delsel" onclick="delSelected()" disabled>删除所选</button>
    <button class="outline-danger" onclick="delScope('day')">清空当天</button>
    <button class="outline-danger" onclick="delScope('month')">清空当月</button>
    <button class="outline-danger" onclick="delScope('before_month')">清空历史数据</button>
   </div>
  </div>
  <div class="card">
   <h3>报告列表</h3>
   <table><thead><tr><th style="width:34px"><input type="checkbox" id="ckall" onchange="toggleAll(this)"></th><th style="width:180px">生成时间</th><th style="width:80px">类型</th><th style="width:90px">大小</th><th>操作</th></tr></thead>
   <tbody id="rows"></tbody></table>
   <p class="muted" id="empty" style="display:none;margin-top:8px">该日期无报告</p>
  </div>
  </div>
  <div id="vBl" class="view" style="display:none">
   <div class="card">
    <h3>已拉黑设备（控制器黑名单）</h3>
    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px">
     <button class="danger" onclick="openBlockModal()">手动拉黑</button>
     <button class="ghost" onclick="loadBlacklist(false)">刷新(读缓存)</button>
     <button class="ghost" onclick="loadBlacklist(true)">立即同步</button>
     <span class="muted" id="blmeta">每天自动同步一次；拉黑/解除成功后也会自动同步</span>
    </div>
    <table style="margin-top:8px"><thead><tr><th style="width:160px">MAC</th><th style="width:130px">备注(本平台拉黑)</th><th>原因</th><th style="width:110px">拉黑时长(秒)</th><th style="width:100px">拉黑时长</th><th style="width:110px">剩余时间</th><th style="width:96px">操作</th></tr></thead>
    <tbody id="blrows"></tbody></table>
   </div>
  </div>
  <div id="vWl" class="view" style="display:none">
   <div class="card">
    <h3>白名单（风险报告豁免）</h3>
    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px">
     <button onclick="openWlModal()">手动加白</button>
     <button class="ghost" onclick="loadWhitelist()">刷新</button>
     <span class="muted" id="wlmeta">命中白名单的设备/用户名，将不在首页风险报告中显示</span>
    </div>
    <table style="margin-top:8px"><thead><tr><th style="width:110px">类型</th><th style="width:200px">值</th><th>备注</th><th style="width:150px">添加时间</th><th style="width:90px">操作</th></tr></thead>
    <tbody id="wlrows"></tbody></table>
   </div>
  </div>
  <div id="vOplog" class="view" style="display:none">
   <div class="card">
    <h3>操作日志</h3>
    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px">
     <div class="chips" style="display:inline-block">
      <span onclick="setOpFilter('all',this)" style="background:#dfe5f3">全部</span>
      <span onclick="setOpFilter('login',this)">登录记录</span>
      <span onclick="setOpFilter('op',this)">操作记录</span>
     </div>
     <button class="ghost" onclick="loadOplog()">刷新</button>
     <span class="muted" id="opmeta">保留最近 2000 条</span>
    </div>
    <table style="margin-top:8px"><thead><tr><th style="width:170px">时间</th><th style="width:100px">类型</th><th style="width:70px">结果</th><th style="width:140px">来源IP</th><th>详情</th></tr></thead>
    <tbody id="oprows"></tbody></table>
   </div>
  </div>
  <div id="vBp" class="view" style="display:none">
   <div class="card" style="padding:14px 18px">
    <div class="bphead">
     <h3>点位图 · 弱电图纸</h3>
     <span class="bpcount" id="bpcount">0</span>
     <span style="flex:1"></span>
     <button onclick="openBpModal()">上传图纸</button>
     <button class="ghost" onclick="loadBp()">刷新</button>
     <button class="ghost" id="bptoggle" onclick="bpToggleList()">收起列表</button>
    </div>
    <div class="chips" id="bptags"><span style="background:#dfe5f3" onclick="bpFilter('',this)">全部</span></div>
    <div class="bplist" id="bplist">
     <table><thead><tr><th style="width:34px"></th><th>名称</th><th style="width:110px">楼层</th><th style="width:80px">类型</th><th style="width:86px">大小</th><th style="width:150px">上传时间</th><th style="width:130px">操作</th></tr></thead>
     <tbody id="bprows"></tbody></table>
     <p class="muted" id="bpnone" style="display:none;margin-top:8px">暂无图纸，点击「上传图纸」添加</p>
    </div>
    <p class="muted" id="bpmeta" style="margin-top:8px"></p>
   </div>
   <div class="card" style="padding:12px 14px">
    <div class="bptool">
     <select id="bpsel" onchange="bpSelect(this.value)"></select>
     <span class="muted" id="bpinfo"></span>
     <span class="gap"></span>
     <span class="grp" id="bppager" style="display:none">
      <button class="ghost" onclick="bpPdfGo(bpPdfNo-1)" title="上一页">‹</button>
      <span class="muted" id="bppageno" style="min-width:64px;text-align:center;display:inline-block">1 / 1</span>
      <button class="ghost" onclick="bpPdfGo(bpPdfNo+1)" title="下一页">›</button>
     </span>
     <span class="grp" id="bpzoomgrp" style="display:none">
      <button class="ghost" onclick="bpZoom(1/1.25)" title="缩小">－</button>
      <span class="muted" id="bpzoom" style="min-width:52px;text-align:center;display:inline-block">100%</span>
      <button class="ghost" onclick="bpZoom(1.25)" title="放大">＋</button>
      <button class="ghost" onclick="bpFit('width')">适应宽度</button>
      <button class="ghost" onclick="bpFit('page')">适应页面</button>
      <button class="ghost" onclick="bpFit('one')">1:1</button>
     </span>
     <span class="muted" id="bppdfhint" style="display:none">PDF 渲染组件不可用，已切换为浏览器内置阅读器</span>
     <span class="muted" id="bpimghint" style="display:none">滚轮上下翻看 · Ctrl+滚轮缩放 · 按住拖动平移</span>
     <button class="ghost" id="bpfull" onclick="bpFull()">全屏</button>
     <a class="btn prev" id="bpopen" target="_blank" rel="noopener">新窗口打开</a>
    </div>
    <div class="bpstage" id="bpstage">
     <p class="ph" id="bpph">尚未选择图纸<br>可从上方列表选择，或直接把文件拖到这里上传</p>
     <div id="bppad">
      <img id="bpimg" style="display:none" alt="图纸" draggable="false">
      <canvas id="bpcvs" style="display:none"></canvas>
     </div>
     <iframe id="bppdf" style="display:none" title="PDF图纸"></iframe>
    </div>
   </div>
  </div>
 </div>
</div>
<div id="modal" onclick="if(event.target===this)closeModal()">
 <div class="inner">
  <div class="bar"><b id="mtitle"></b>
   <span><a id="mdl" class="btn dl" download>下载</a>
   <button class="ghost" onclick="closeModal()">关闭</button></span></div>
  <iframe id="mframe"></iframe>
 </div>
</div>
<div id="bmodal" onclick="if(event.target===this)closeBlockModal()">
 <div class="box">
  <h3>手动拉黑设备</h3>
  <div class="tip">设备将立即断网，直到手动解除。支持 aa:bb:cc:dd:ee:ff / aa-bb-cc-dd-ee-ff / aabbccddeeff，自动规范化</div>
  <label>MAC 地址 *</label>
  <input type="text" id="mMac" placeholder="如 aa:bb:cc:dd:ee:ff" maxlength="17" style="font-family:Consolas,monospace" onkeydown="if(event.key==='Enter')manualBlockSubmit()">
  <label>备注（可选，如设备归属人）</label>
  <input type="text" id="mNote" placeholder="如：张三的私人电脑" maxlength="100" onkeydown="if(event.key==='Enter')manualBlockSubmit()">
  <div class="ops">
   <button class="ghost" style="margin-left:0" onclick="closeBlockModal()">取消</button>
   <button class="danger" id="mGo" onclick="manualBlockSubmit()">确认拉黑</button>
  </div>
 </div>
</div>
<div id="bpmodal" onclick="if(event.target===this)closeBpModal()">
 <div class="box">
  <h3>上传图纸</h3>
  <div class="tip">支持 PDF / PNG / JPG / GIF / WEBP / BMP，单个文件最大 150MB；PDF 用浏览器内置阅读器打开，大文件也能适应页面显示</div>
  <div class="dropzone" id="bpdrop" onclick="$('bpfile').click()">
   <div id="bpdroptxt">点击选择文件，或把文件拖到这里</div>
   <input type="file" id="bpfile" accept=".pdf,.png,.jpg,.jpeg,.gif,.webp,.bmp" style="display:none" onchange="bpPickFile(this)">
  </div>
  <label>图纸名称</label>
  <input type="text" id="bpName" maxlength="80" placeholder="如：1F 弱电点位图">
  <label>楼层标签（可直接输入新楼层）</label>
  <input type="text" id="bpTag" maxlength="30" list="bpTagList" placeholder="如：1F / B1 / 3F-A区">
  <datalist id="bpTagList"></datalist>
  <div class="bpbar" id="bpbar"><i id="bpbarin"></i></div>
  <div class="ops">
   <button class="ghost" style="margin-left:0" onclick="closeBpModal()">取消</button>
   <button id="bpGo" onclick="bpSubmit()">上传</button>
  </div>
 </div>
</div>
<div id="bpedit" onclick="if(event.target===this)closeBpEdit()">
 <div class="box">
  <h3>编辑图纸</h3>
  <div class="tip" id="bemeta"></div>
  <label>图纸名称</label>
  <input type="text" id="beName" maxlength="80" placeholder="如：1F 弱电点位图">
  <label>楼层标签</label>
  <input type="text" id="beTag" maxlength="30" list="bpTagList" placeholder="如：1F / B1 / 3F-A区">
  <label>选择已有楼层</label>
  <div class="chips" id="beChips"></div>
  <div class="ops">
   <button class="ghost" style="margin-left:0" onclick="closeBpEdit()">取消</button>
   <button id="beGo" onclick="bpEditSubmit()">保存</button>
  </div>
 </div>
</div>
<div id="udmodal" onclick="if(event.target===this)closeUd()">
 <div class="box">
  <div class="udhead">
   <div>
    <h3 id="udtitle">用户设备</h3>
    <div class="tip" id="udmeta"></div>
   </div>
   <span class="udx" onclick="closeUd()" title="关闭（Esc）">&#10005;</span>
  </div>
  <div class="udbody" id="udbody"></div>
 </div>
</div>
<div id="wlmodal" onclick="if(event.target===this)closeWlModal()">
 <div class="box">
  <h3>加入白名单</h3>
  <div class="tip">白名单两种类型：<b>设备(MAC)</b> 只豁免该台设备；<b>用户名</b> 豁免该用户名下的所有设备（用户名会自动归一化，忽略大小写与域名前缀）。命中后这些设备将不在首页风险报告中显示。</div>
  <label>类型</label>
  <div class="chips" id="wltypechips" style="display:inline-block;margin:0 0 12px">
   <span data-t="mac" onclick="wlPickType('mac',this)" style="background:#dfe5f3">设备（MAC）</span>
   <span data-t="user" onclick="wlPickType('user',this)">用户名</span>
  </div>
  <label id="wlvalLabel">MAC 地址 *</label>
  <input type="text" id="wlValue" maxlength="128" style="font-family:Consolas,monospace" onkeydown="if(event.key==='Enter')wlSubmit()">
  <label>备注（可选）</label>
  <input type="text" id="wlNote" maxlength="100" placeholder="如：IT 同事的测试机" onkeydown="if(event.key==='Enter')wlSubmit()">
  <div class="ops">
   <button class="ghost" style="margin-left:0" onclick="closeWlModal()">取消</button>
   <button id="wlGo" onclick="wlSubmit()">确认加白</button>
  </div>
 </div>
</div>
<script src="/static/pdfjs/pdf.min.js"></script>
<script>
const $=id=>document.getElementById(id);
function kind(f){return f.endsWith('.pdf')?'PDF':f.endsWith('.csv')?'CSV':'HTML'}
function fmtSize(n){return n>1048576?(n/1048576).toFixed(1)+' MB':(n/1024).toFixed(0)+' KB'}
// 未登录时连「有哪些页面」都不给看：导航、内容区一起藏掉，只留登录框
function showLogin(){$('login').style.display='block';$('app').style.display='none';$('logout').style.display='none';$('nav').style.display='none';document.body.classList.remove('bpwide')}
function showApp(){$('login').style.display='none';$('app').style.display='block';$('logout').style.display='inline';$('nav').style.display='flex';switchView('vCritical');resumeRun()}
async function me(){try{const r=await fetch('/api/me');r.ok?showApp():showLogin()}catch(e){showLogin()}}
async function login(){
 $('lerr').style.display='none';
 const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:$('pwd').value})});
 if(r.ok){location.reload();return}   // 重新拉一次页面，由服务端决定给不给完整界面
 const d=await r.json().catch(()=>({}));
 $('lerr').textContent=d.msg||'口令错误';$('lerr').style.display='block';
}
async function logout(){await fetch('/api/logout',{method:'POST'});location.reload()}
async function jget(u){const r=await fetch(u);if(r.status===401){showLogin();throw new Error('unauth')}return r.json()}
async function loadDates(){
 try{
  const d=await jget('/api/dates');const el=$('chips');el.innerHTML='';
  const list=d.dates||[];
  if(!list.length){el.innerHTML='<span class="muted">暂无报告</span>';return}
  list.forEach(dt=>{const s=document.createElement('span');s.textContent=dt;
   s.onclick=()=>{$('date').value=dt;loadReports()};el.appendChild(s)});
  if(!$('date').value){$('date').value=list[0];loadReports()}
 }catch(e){}
}
async function loadReports(){
 const dt=$('date').value;if(!dt)return;
 let d;try{d=await jget('/api/reports?date='+dt)}catch(e){return}
 const rows=$('rows');rows.innerHTML='';
 $('ckall').checked=false;updDel();
 const list=d.reports||[];
 $('empty').style.display=list.length?'none':'block';
 list.forEach(r=>{
  const tr=document.createElement('tr');
  const delBtn='<a class="btn" style="background:#fff;color:#dc3545;border:1px solid #dc3545" onclick="delOne(\\''+r.file+'\\')">删除</a>';
  const ops=r.ext==='csv'
   ?'<a class="btn dl" href="/report?file='+r.file+'&dl=1" download>下载</a>'+delBtn
   :'<a class="btn prev" onclick="preview(\\''+r.file+'\\')">预览</a><a class="btn dl" href="/report?file='+r.file+'&dl=1" download>下载</a>'+delBtn;
  tr.innerHTML='<td><input type="checkbox" class="ck" value="'+r.file+'" onchange="updDel()"></td><td>'+r.time+'</td><td>'+kind(r.file)+'</td><td>'+fmtSize(r.size)+'</td><td>'+ops+'</td>';
  rows.appendChild(tr);
 });
}
function toggleAll(c){document.querySelectorAll('.ck').forEach(k=>k.checked=c.checked);updDel()}
function updDel(){
 const n=document.querySelectorAll('.ck:checked').length;
 $('delsel').disabled=(n===0);
 $('delsel').textContent=n?('删除所选('+n+')'):'删除所选';
}

// ---- 立即执行审计：点击即禁用按钮，多次点击只发一次；运行中轮询状态 ----
// 后端是两步：先采集无线数据（约20秒），再据最新数据审计，前端按 phase 显示进度
let polling=false;
const RUN_HINT0=$('runhint')?$('runhint').textContent:'';
function runHint(t){const h=$('runhint');if(h)h.textContent=t||RUN_HINT0}
async function runAudit(){
 const b=$('runbtn');if(b.disabled)return;   // 防连点：第一次点击立即禁用
 b.disabled=true;b.textContent='正在启动...';
 let r;
 try{r=await fetch('/api/run',{method:'POST'})}catch(e){b.disabled=false;b.textContent='立即执行审计';runHint();return}
 const d=await r.json().catch(()=>({}));
 if(r.ok||r.status===409){pollRun()}
 else{b.disabled=false;b.textContent='立即执行审计';runHint();alert(d.msg||'触发失败')}
}
async function pollRun(){
 const b=$('runbtn');if(polling)return;polling=true;
 try{
  const d=await jget('/api/run_status');
  if(d.running){
   const t=d.started_at?new Date(d.started_at*1000).toLocaleTimeString():'';
   if(d.phase==='collecting'){
    b.textContent='采集无线数据中...';
    runHint('正在执行已审核采集器，完成后验证源时间与设备快照');
   }else{
    b.textContent='审计运行中...';
    runHint((d.phase==='validating'?'正在验证只读源新鲜度':'正在审计已验证的源快照')+(t?'（'+t+' 启动）':''));
   }
   polling=false;setTimeout(pollRun,3000);return;
  }
  b.disabled=false;b.textContent='立即执行审计';runHint();
  if(d.finished_at){
   // 手动审计生成的是当天报告：先刷新报告列表（回到报告查询页时是最新的），
   // 再自动跳到「风险设备」页并重新拉一次最新报告——用户点完就能直接看这次审计的结果
   const p=n=>String(n).padStart(2,'0');const now=new Date();
   $('date').value=now.getFullYear()+'-'+p(now.getMonth()+1)+'-'+p(now.getDate());
   loadDates();loadReports();
   if($('vCritical'))switchView('vCritical');   // 跳回风险设备页（内部会 loadCritical 拉最新报告）
   if(d.ok===false)alert(d.msg||'上次手动审计运行失败，请查看服务器 output/logs/web_manual_run.log');
   else if(d.freshness!=='fresh')alert('本轮源数据不可用或已过期；历史报告不能代表当前状态');
  }
 }catch(e){}
 polling=false;
}
// 刷新页面后如果审计还在跑（采集约20秒+审计），恢复禁用态与轮询，别让用户以为能重复点
async function resumeRun(){
 try{
  const d=await jget('/api/run_status');
  if(d.running){const b=$('runbtn');if(b)b.disabled=true;pollRun()}
 }catch(e){}
}

// ---- 删除：单条不确认；多选/清空当天/当月需额外确认 ----
async function postDelete(body,okMsg){
 const r=await fetch('/api/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const d=await r.json().catch(()=>({}));
 if(r.ok){
  const n=d.deleted||0;const err=(d.errors&&d.errors.length)?('\\n失败 '+d.errors.length+' 个: '+d.errors.map(e=>e[0]).join(', ')):'';
  alert('已删除 '+n+' 个报告'+(okMsg?'\\n'+okMsg:'')+err);
  loadDates();loadReports();
 }else{alert(d.msg||'删除失败')}
}
function delOne(f){postDelete({files:[f]})}   // 单条删除：不确认，直接删
function delSelected(){
 const files=[...document.querySelectorAll('.ck:checked')].map(c=>c.value);
 if(!files.length)return;
 if(!confirm('确认删除所选的 '+files.length+' 个报告？删除后不可恢复！'))return;
 postDelete({files:files});
}
function preview(f){$('mtitle').textContent=f;$('mdl').href='/report?file='+f+'&dl=1';$('mframe').src='/report?file='+f;$('modal').style.display='block'}
function closeModal(){$('modal').style.display='none';$('mframe').src='about:blank'}

// ---- 视图切换 ----
function esc(s){return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
function switchView(id){
 document.querySelectorAll('.view').forEach(v=>v.style.display='none');
 document.getElementById(id).style.display='block';
 document.querySelectorAll('.nav .tab').forEach(t=>t.classList.toggle('active',t.id==='tab-'+id));
 document.body.classList.toggle('bpwide',id==='vBp');
 if(id==='vCritical')loadCritical();
 if(id==='vBl')loadBlacklist();
 if(id==='vWl')loadWhitelist();
 if(id==='vOplog')loadOplog();
 if(id==='vReports'){loadDates();loadReports()}
 if(id==='vBp'){window.scrollTo(0,0);loadBp();setTimeout(bpResize,0)}
}

// ---- 风险设备明细（高危/中高/中分组）+ 拉黑 ----
const RISK_GROUPS=[['critical','高危','#dc3545'],['high','中高','#e67e22'],['medium','中','#f0ad4e']];
async function loadCritical(){
 let d;try{d=await jget('/api/latest_risky')}catch(e){return}
 lastUd=d.ud||null;
 // 把「设备数量」这一列的统计口径写进 meta：为什么是 0、有没有放宽窗口、查库有没有失败，一眼能看出来
 const u=lastUd||{};
 let udTxt='';
 if(u.enabled===false)udTxt=' | 设备数量：已关闭';
 else if(u.err)udTxt=' | 设备数量统计失败：'+u.err;
 else if(u.fallback)udTxt=' | 设备数量：默认近 '+u.minutes+' 分钟无数据，已放宽到近 '+fmtWin(u.used_minutes)+'（窗口内 '+u.rows+' 行）';
 else if(u.minutes)udTxt=' | 设备数量：近 '+fmtWin(u.minutes)+(u.essid?(' / '+u.essid):'')+'（窗口内 '+u.rows+' 行）';
 $('cmeta').textContent=(d.error?('解析失败: '+d.error):(d.scan_time?('报告: '+d.report+' | 扫描时间: '+d.scan_time):'暂无报告'))+udTxt;
 const list=d.items||[];
 $('cempty').style.display=list.length?'none':'block';
 let html='';
 RISK_GROUPS.forEach(([lv,label,color])=>{
  const items=list.filter(it=>it.risk_level===lv);
  html+='<div style="margin:14px 0 0;padding:6px 12px;background:'+color+'15;border-left:4px solid '+color+';border-radius:4px;font-size:13px;font-weight:bold;color:'+color+'">'+label+'<span style="opacity:.85;font-weight:normal">（'+items.length+' 台）</span></div>';
  if(!items.length){html+='<p class="muted" style="font-size:12px;margin:6px 0 2px">无</p>';return}
  html+='<table style="margin-top:6px"><thead><tr><th style="width:110px">IP</th><th style="width:120px">用户名</th><th style="width:80px">设备数量</th><th style="width:150px">MAC</th><th style="width:130px">设备类型</th><th style="width:70px">置信度</th><th>判定条件</th><th style="width:86px">操作</th></tr></thead><tbody>';
  items.forEach(it=>{
   const btn='<span style="display:inline-flex;align-items:center;gap:6px;white-space:nowrap">'
    +'<button class="danger" style="padding:4px 10px;font-size:12px;line-height:18px" data-mac="'+esc(it.mac)+'" data-name="'+esc(it.name||'')+'" data-ip="'+esc(it.ip)+'" onclick="blockMac(this)">拉黑</button>'
    +'<button class="outline" style="padding:4px 10px;font-size:12px;line-height:18px" data-mac="'+esc(it.mac)+'" data-name="'+esc(it.name||'')+'" onclick="whitelistThis(this)">加白</button>'
    +'</span>';
   html+='<tr><td class="mono">'+esc(it.ip)+'</td><td>'+esc(it.name||'-')+'</td>'
    +'<td>'+userCountCell(it)+'</td>'
    +'<td class="mono">'+esc(it.mac)+'</td>'
    +'<td>'+esc(it.terminal)+(it.os?' / '+esc(it.os):'')+'</td><td>'+esc(it.confidence)+'</td>'
    +'<td class="muted" style="font-size:11px">'+esc(it.chain)+'</td><td>'+btn+'</td></tr>';
  });
  html+='</tbody></table>';
 });
 $('cbody').innerHTML=html;
}
// 「设备数量」单元格：正整数=该用户名下的设备台数（可点看明细）；0=库里没这个用户名；-1=查库失败
// lastUd 是 /api/latest_risky 带回的统计自述（实际窗口/是否放宽/查库错误），用来解释这一列为什么是 0 或 -
let lastUd=null;
function fmtWin(m){m=Math.round(m||0);return m>=1440?(Math.round(m/1440*10)/10)+' 天':m+' 分钟'}
function udTip(){
 const u=lastUd||{};
 if(u.enabled===false)return'；设备数量统计已关闭';
 if(u.err)return'；统计查库失败：'+u.err;
 if(u.fallback)return'；默认近 '+u.minutes+' 分钟无数据，已自动放宽到近 '+fmtWin(u.used_minutes)+' 统计';
 return'；统计窗口：近 '+fmtWin(u.minutes||60)+(u.essid?(' / '+u.essid):'');
}
function userCountCell(it){
 const n=it.user_count,name=it.name||'';
 if(!name)return '<span class="ucz" title="该行没有用户名（报告里设备名为空），无法统计">-</span>';
 if(n===null||n===undefined)return '<span class="ucz" title="统计已关闭">-</span>';
 if(n<0)return '<span class="ucz" title="数据库查询失败，稍后重试">-</span>';
 const tip='点击查看「'+name+'」名下的设备（ip / 用户名 / mac / 设备类型）';
 if(n===0)return '<span class="ucz" title="'+esc(name)+' 在用户表里没有匹配记录'+esc(udTip())+'">0</span>';
 return '<a class="auc" data-user="'+esc(name)+'" title="'+esc(tip)+esc(udTip())+'" onclick="showUserDevices(this)">'+n+'</a>';
}
function closeUd(){$('udmodal').style.display='none'}
// 点数字弹窗：展示该用户名下的设备明细（遮罩点击 / 右上角X / Esc 都能关）
async function showUserDevices(el){
 const name=el.dataset.user||'';
 $('udmodal').style.display='block';
 $('udtitle').textContent=(name||'未知用户')+' 的设备';
 $('udmeta').textContent='正在查询...';
 $('udbody').innerHTML='<p class="muted" style="padding:12px">加载中...</p>';
 let d;try{d=await jget('/api/user_devices?name='+encodeURIComponent(name))}catch(e){return}
 if(d.ok===false){$('udmeta').textContent=d.msg||'查询失败';$('udbody').innerHTML='';return}
 const list=d.items||[];
 const u=d.ud||{},used=u.used_minutes||d.window_minutes;
 const winTxt=u.fallback?('近 '+fmtWin(used)+'（默认近 '+d.window_minutes+' 分钟无数据，已自动放宽）'):('近 '+fmtWin(used));
 $('udtitle').textContent=(d.user||name)+' 的设备';
 $('udmeta').textContent='共 '+d.count+' 台 · 统计范围 '+(d.essid||'全部SSID')+' · '+winTxt
  +(d.synced_at?(' · 数据时间 '+new Date(d.synced_at*1000).toLocaleTimeString()):'')
  +' · 设备类型为控制器上报值';
 const body=list.length?list.map(it=>'<tr><td class="mono">'+esc(it.ip)+'</td><td>'+esc(it.name||'-')+'</td>'
  +'<td class="mono">'+esc(it.mac)+'</td><td>'+esc(it.device_type||'-')+'</td></tr>').join('')
  :'<tr><td colspan="4" class="muted">未查到该用户名下的设备</td></tr>';
 $('udbody').innerHTML='<table><thead><tr><th style="width:128px">IP</th><th>用户名</th>'
  +'<th style="width:150px">MAC</th><th style="width:120px">设备类型</th></tr></thead><tbody>'+body+'</tbody></table>';
}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('udmodal').style.display==='block')closeUd()});
async function blockMac(btn){
 if(btn.disabled)return;
 const mac=btn.dataset.mac,name=btn.dataset.name||'',ip=btn.dataset.ip||'';
 if(!confirm('确认将 '+mac+' 下发到控制器黑名单？\\n该设备将立即断网，直到手动解除！'))return;
 btn.disabled=true;btn.textContent='下发中...';
 let r;try{r=await fetch('/api/block',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mac,name,dev_ip:ip})})}catch(e){btn.disabled=false;btn.textContent='拉黑';return}
 const d=await r.json().catch(()=>({}));
 if(r.ok){btn.textContent='已拉黑';alert(d.msg+(name?'（备注: '+name+'）':''))}
 else{btn.disabled=false;btn.textContent='拉黑';alert(d.msg||'操作失败')}
}

// ---- 白名单（风险报告豁免）----
let wlType='mac';
let wlName='',wlMac='';   // 从风险报告行点入时带入的该行用户名/MAC，切类型时自动填入
function wlPickType(t,el){
 wlType=t;
 document.querySelectorAll('#wltypechips span').forEach(s=>s.style.background='');
 el.style.background='#dfe5f3';
 $('wlvalLabel').textContent=t==='mac'?'MAC 地址 *':'用户名 *';
 $('wlValue').placeholder=t==='mac'?'如 aa:bb:cc:dd:ee:ff':'如 irene.lu';
 // 切类型时自动填当前行对应的值（不强制手输；无行上下文则为空）
 $('wlValue').value=t==='mac'?(wlMac||''):(wlName||'');
}
// 从风险报告的「加白」按钮点进来：自动带上该行的 MAC / 用户名，默认按 MAC 加白
function whitelistThis(el){
 wlMac=el.dataset.mac||'';wlName=el.dataset.name||'';
 $('wlNote').value='';
 // 有 MAC 默认按 mac；没有 MAC 只有用户名时切 user
 const t=wlMac?'mac':'user';
 wlPickType(t,document.querySelector('#wltypechips span[data-t="'+t+'"]'));
 $('wlmodal').style.display='block';
 setTimeout(()=>$('wlValue').focus(),50);
}
function openWlModal(){
 // 手动加白：无行上下文，清空预填
 wlMac='';wlName='';
 $('wlNote').value='';
 wlPickType(wlType,document.querySelector('#wltypechips span[data-t="'+wlType+'"]'));
 $('wlmodal').style.display='block';
 setTimeout(()=>$('wlValue').focus(),50);
}
function closeWlModal(){$('wlmodal').style.display='none'}
async function wlSubmit(){
 const go=$('wlGo');
 if(go.disabled)return;
 const value=$('wlValue').value.trim(),note=$('wlNote').value.trim();
 if(!value)return alert('请输入'+(wlType==='mac'?' MAC 地址':'用户名'));
 go.disabled=true;go.textContent='提交中...';
 let r;try{r=await fetch('/api/whitelist_add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:wlType,value,note})})}catch(e){go.disabled=false;go.textContent='确认加白';return}
 const d=await r.json().catch(()=>({}));
 go.disabled=false;go.textContent='确认加白';
 if(r.ok){closeWlModal();alert(d.msg||'已加白');loadWhitelist();loadCritical()}
 else{alert(d.msg||'操作失败')}
}
async function loadWhitelist(){
 const tb=$('wlrows');
 tb.innerHTML='<tr><td colspan="5" class="muted">加载中...</td></tr>';
 let d;try{d=await jget('/api/whitelist')}catch(e){return}
 if(!d.ok){tb.innerHTML='<tr><td colspan="5" class="muted">'+esc(d.msg||'读取失败')+'</td></tr>';return}
 const list=d.items||[];
 $('wlmeta').textContent='命中白名单的设备/用户名，将不在首页风险报告中显示'+(d.enabled===false?'（白名单功能已关闭）':'（共 '+d.count+' 条）');
 if(!list.length){tb.innerHTML='<tr><td colspan="5" class="muted">白名单为空，可在风险报告行点「加白」或上方「手动加白」添加</td></tr>';return}
 tb.innerHTML='';
 list.forEach(it=>{
  const typ=it.type==='user'?'用户名':'设备';
  const color=it.type==='user'?'#4a6cf7':'#11998e';
  const tr=document.createElement('tr');
  tr.innerHTML='<td><span style="color:#fff;background:'+color+';border-radius:10px;padding:2px 10px;font-size:11px">'+typ+'</span></td>'
   +'<td class="mono">'+esc(it.value)+'</td>'
   +'<td>'+esc(it.note||'-')+'</td>'
   +'<td>'+esc(it.time||'-')+'</td>'
   +'<td><button class="outline-danger" style="padding:4px 10px;font-size:12px" data-t="'+esc(it.type)+'" data-v="'+esc(it.value)+'" onclick="wlDelete(this)">删除</button></td>';
  tb.appendChild(tr);
 });
}
async function wlDelete(el){
 if(el.disabled)return;
 const t=el.dataset.t,v=el.dataset.v;
 if(!confirm('确认删除白名单：'+(t==='user'?'用户名 ':'设备 ')+v+' ？\\n删除后该设备将重新出现在风险报告中。'))return;
 el.disabled=true;el.textContent='删除中...';
 let r;try{r=await fetch('/api/whitelist_delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:t,value:v})})}catch(e){el.disabled=false;el.textContent='删除';return}
 const d=await r.json().catch(()=>({}));
 el.disabled=false;el.textContent='删除';
 if(r.ok){alert(d.msg||'已删除');loadWhitelist();loadCritical()}
 else{alert(d.msg||'操作失败')}
}

// ---- 黑名单查询 + 解除 ----
function fmtDur(s){
 if(typeof s!=='number')return String(s??'-');
 if(s<=0)return '0';
 const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);
 return ((d?d+'天':'')+(h?h+'小时':'')+(m&&!d?m+'分':''))||s+'秒';
}
async function loadBlacklist(force){
 const tb=$('blrows');
 const NC=7;
 tb.innerHTML='<tr><td colspan="'+NC+'" class="muted">'+(force?'正在实时同步控制器...':'正在读取缓存...')+'</td></tr>';
 let d;try{d=await jget('/api/blacklist'+(force?'?refresh=1':''))}catch(e){return}
 if(d.synced_at){
  const st=new Date(d.synced_at*1000).toLocaleString();
  $('blmeta').textContent='最后同步: '+st+(d.source==='live'?'（实时）':'（缓存）')+(d.msg?(' | '+d.msg):'');
 }
 if(!d.ok){tb.innerHTML='<tr><td colspan="'+NC+'" class="muted">'+esc(d.msg||'查询失败')+'</td></tr>';return}
 const list=d.items||[];
 if(!list.length){tb.innerHTML='<tr><td colspan="'+NC+'" class="muted">黑名单为空</td></tr>';return}
 tb.innerHTML='';
 list.forEach(it=>{
  const tr=document.createElement('tr');
  let note='<span class="muted">-</span>';
  if(it.note){
   const n=it.note;
   note=(n.user?esc(n.user):'')+(n.note?(n.user?'<br>':'')+esc(n.note):'')
    +(n.time?'<span class="muted" style="font-size:11px"><br>'+esc(n.time)+(n.ip?' · '+esc(n.ip):'')+'</span>':'');
   if(!note)note='<span class="muted">-</span>';
  }
  tr.innerHTML='<td class="mono">'+esc(it.mac)+'</td><td>'+note+'</td><td>'+esc(it.reason)+'</td>'
   +'<td>'+(typeof it.block_time==='number'?it.block_time:esc(it.block_time))+'</td>'
   +'<td>'+esc(fmtDur(it.block_time))+'</td><td>'+esc(fmtDur(it.remaining))+'</td>'
   +'<td><button class="outline-danger" style="padding:4px 10px;font-size:12px" onclick="unblockMac(this,\\''+it.mac+'\\')">解除拉黑</button></td>';
  tb.appendChild(tr);
 });
}
async function unblockMac(btn,mac){
 if(btn.disabled)return;
 if(!confirm('确认将 '+mac+' 从控制器黑名单移除？\\n该设备将恢复上网！'))return;
 btn.disabled=true;btn.textContent='下发中...';
 let r;try{r=await fetch('/api/unblock',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mac})})}catch(e){btn.disabled=false;btn.textContent='解除拉黑';return}
 const d=await r.json().catch(()=>({}));
 if(r.ok){btn.textContent='已解除';alert(d.msg);loadBlacklist()}
 else{btn.disabled=false;btn.textContent='解除拉黑';alert(d.msg||'操作失败')}
}
function normMac(v){
 v=String(v||'').trim().replace(/[:-]/g,'').toLowerCase();
 if(!/^[0-9a-f]{12}$/.test(v))return null;
 return v.match(/../g).join(':');
}
function openBlockModal(){$('bmodal').style.display='block';$('mMac').value='';$('mNote').value='';setTimeout(()=>$('mMac').focus(),50)}
function closeBlockModal(){$('bmodal').style.display='none'}
async function manualBlockSubmit(){
 const go=$('mGo');
 if(go.disabled)return;
 const mac=normMac($('mMac').value),note=$('mNote').value.trim();
 if(!mac)return alert('MAC 格式不正确，应为 aa:bb:cc:dd:ee:ff');
 if(!confirm('确认手动拉黑 '+mac+' ？\\n该设备将立即断网，直到手动解除！'))return;
 go.disabled=true;go.textContent='下发中...';
 let r;try{r=await fetch('/api/block',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mac,note,manual:true})})}catch(e){go.disabled=false;go.textContent='确认拉黑';return}
 const d=await r.json().catch(()=>({}));
 go.disabled=false;go.textContent='确认拉黑';
 if(r.ok){closeBlockModal();alert(d.msg+(note?'\\n备注已记录: '+note:''));loadBlacklist(true)}
 else{alert(d.msg||'操作失败')}
}
// ---- 操作日志 ----
let opFilter='all';
function setOpFilter(f,el){
 opFilter=f;
 document.querySelectorAll('#vOplog .chips span').forEach(s=>s.style.background='');
 el.style.background='#dfe5f3';
 loadOplog();
}
async function loadOplog(){
 const tb=$('oprows');
 tb.innerHTML='<tr><td colspan="5" class="muted">加载中...</td></tr>';
 let d;try{d=await jget('/api/oplog?limit=300')}catch(e){return}
 const list=(d.items||[]).filter(it=>opFilter==='all'||(opFilter==='login'?String(it.kind).startsWith('login'):!String(it.kind).startsWith('login')));
 if(!list.length){tb.innerHTML='<tr><td colspan="5" class="muted">暂无记录</td></tr>';return}
 const KINDS={login_ok:['登录成功','#11998e'],login_fail:['登录失败','#dc3545'],run:['手动执行','#4a6cf7'],block:['拉黑','#dc3545'],unblock:['解除拉黑','#e67e22'],wl_add:['加白','#4a6cf7'],wl_del:['删除白名单','#e67e22'],bp_upload:['上传图纸','#4a6cf7'],bp_update:['修改图纸','#e67e22'],bp_delete:['删除图纸','#dc3545']};
 tb.innerHTML='';
 list.forEach(it=>{
  const m=KINDS[it.kind]||[esc(it.kind),'#8a8f99'];
  const tr=document.createElement('tr');
  if(it.ok===false)tr.style.background='#fff5f5';
  tr.innerHTML='<td class="mono">'+esc(it.time)+'</td>'
   +'<td><span style="color:#fff;background:'+m[1]+';border-radius:10px;padding:2px 10px;font-size:11px">'+m[0]+'</span></td>'
   +'<td>'+(it.ok===false?'<span style="color:#dc3545">失败</span>':'<span style="color:#11998e">成功</span>')+'</td>'
   +'<td class="mono">'+esc(it.ip||'-')+'</td><td style="font-size:12px">'+esc(it.detail||'')+'</td>';
  tb.appendChild(tr);
 });
}
function delScope(scope){
 if(scope==='day'){
  const dt=$('date').value;if(!dt)return alert('请先选择日期');
  if(!confirm('确认清空 '+dt+' 的全部报告？删除后不可恢复！'))return;
  postDelete({scope:'day',date:dt});
 }else if(scope==='before_month'){
  const now=new Date();
  const mo=now.getFullYear()+'-'+String(now.getMonth()+1).padStart(2,'0');
  if(!confirm('确认清空 '+mo+' 之前（不含当月）的所有历史报告？删除后不可恢复！'))return;
  if(!confirm('再次确认：将删除本月之前所有历史报告（含HTML/PDF/CSV），确定继续吗？'))return;
  postDelete({scope:'before_month',month:mo});
 }else{
  const dt=$('date').value;if(!dt)return alert('请先选择日期');
  const mo=dt.slice(0,7);
  if(!confirm('确认清空 '+mo+' 整月的全部报告？删除后不可恢复！'))return;
  if(!confirm('再次确认：将删除 '+mo+' 当月所有报告（含HTML/PDF/CSV），确定继续吗？'))return;
  postDelete({scope:'month',month:mo});
 }
}
// ---- 点位图（弱电图纸）----
let bpItems=[],bpCur='',bpFile=null,bpFilterTag='',bpScale=1,bpDrag=null,bpEditStored='',bpLastFit='page',bpListOpen=true,bpLastVp=[0,0];
// PDF 页面内渲染状态（pdf.js）
let bpPdfDoc=null,bpPdfNo=1,bpPdfTotal=1,bpPdfW=0,bpPdfH=0,bpPdfBusy=false,bpPdfPending=false,bpPdfTimer=null;
function bpFmt(t){const d=new Date(t*1000),p=n=>String(n).padStart(2,'0');
 return d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes())}
function bpKind(e){return e==='pdf'?'PDF':'图片'}
// 当前展示形态：pdf=pdf.js 页面内渲染 / img=图片 / iframe=PDF降级为内置阅读器 / none
function bpModeNow(){
 if($('bpcvs').style.display!=='none')return 'pdf';
 if($('bpimg').style.display!=='none')return 'img';
 if($('bppdf').style.display!=='none')return 'iframe';
 return 'none';
}
function bpIsPdf(){const m=bpModeNow();return m==='pdf'||m==='iframe'}
function bpActive(){const m=bpModeNow();return m==='pdf'?$('bpcvs'):(m==='img'?$('bpimg'):null)}
function bpReady(){const m=bpModeNow();return m==='img'?$('bpimg').naturalWidth>0:(m==='pdf'?bpPdfW>0:false)}
function bpW(){return bpModeNow()==='img'?$('bpimg').naturalWidth:bpPdfW}
function bpH(){return bpModeNow()==='img'?$('bpimg').naturalHeight:bpPdfH}
function bpSyncToolbar(mode){
 const g=(id,on,disp)=>{$(id).style.display=on?(disp||'inline'):'none'};
 g('bpzoomgrp',mode==='pdf'||mode==='img','inline-flex');
 g('bppager',mode==='pdf'&&bpPdfTotal>1,'inline-flex');
 g('bpimghint',mode==='pdf'||mode==='img');
 g('bppdfhint',mode==='iframe');
}
async function loadBp(){
 let d;try{d=await jget('/api/blueprints')}catch(e){return}
 bpItems=d.items||[];
 const tags=d.tags||[];
 const box=$('bptags');box.innerHTML='';
 const all=document.createElement('span');all.textContent='全部';all.onclick=()=>bpFilter('',all);box.appendChild(all);
 tags.forEach(t=>{const s=document.createElement('span');s.textContent=t;s.onclick=()=>bpFilter(t,s);box.appendChild(s)});
 bpTagStyle();
 $('bpTagList').innerHTML=tags.map(t=>'<option value="'+esc(t)+'">').join('');
 $('bpcount').textContent=bpItems.length;
 const sel=$('bpsel');sel.innerHTML='<option value="">— 选择图纸 —</option>';
 bpItems.forEach(it=>{const o=document.createElement('option');o.value=it.stored;
  o.textContent=it.name+(it.tag?('（'+it.tag+'）'):'');sel.appendChild(o)});
 bpRender();
 let want=(d.last&&bpItems.some(i=>i.stored===d.last))?d.last:(localStorage.getItem('bp_last')||'');
 if(!bpItems.some(i=>i.stored===want))want=bpItems.length?bpItems[0].stored:'';
 if(want)bpSelect(want);else bpClear();
 $('bpmeta').textContent='共 '+bpItems.length+' 张图纸｜支持 PDF / 图片，可自定义名称与楼层标签，也可直接把文件拖到图纸区上传';
 bpResize();
}
function bpToggleList(){
 bpListOpen=!bpListOpen;
 $('bplist').classList.toggle('hide',!bpListOpen);
 $('bptoggle').textContent=bpListOpen?'收起列表':'展开列表';
 bpResize();
}
// 图纸区不再写死高度：内容多高卡片就多高，滚动由浏览器页面负责。
// 函数保留（多处调用），只做「视口变了就重新贴合比例」这一件事。
function bpResize(){bpLastVp=bpView()}
function bpFull(){
 const el=$('bpstage');
 if(document.fullscreenElement||document.webkitFullscreenElement){
  const x=document.exitFullscreen||document.webkitExitFullscreen;
  if(x)try{x.call(document)}catch(e){};return;
 }
 const fn=el.requestFullscreen||el.webkitRequestFullscreen||el.msRequestFullscreen;
 if(!fn){alert('当前浏览器不支持全屏，可用「新窗口打开」');return}
 const p=fn.call(el);if(p&&p.catch)p.catch(()=>alert('进入全屏被浏览器拒绝'));
}
document.addEventListener('fullscreenchange',()=>{
 $('bpfull').textContent=document.fullscreenElement?'退出全屏':'全屏';
 setTimeout(()=>{
  bpResize();
  if(bpReady())bpFit(bpLastFit==='free'?'page':bpLastFit);
 },120);
});
function bpTagStyle(){
 const chips=[...document.querySelectorAll('#bptags span')];
 chips.forEach(s=>{const on=(s.textContent===bpFilterTag)||(s.textContent==='全部'&&!bpFilterTag);
  s.style.background=on?'#dfe5f3':'';s.style.fontWeight=on?'bold':''});
}
function bpFilter(t,el){
 bpFilterTag=t;bpTagStyle();bpRender();
 if(t){const first=bpItems.find(i=>i.tag===t);if(first)bpSelect(first.stored)}
}
function bpRender(){
 const tb=$('bprows');tb.innerHTML='';
 const list=bpItems.filter(i=>!bpFilterTag||i.tag===bpFilterTag);
 $('bpnone').style.display=list.length?'none':'block';
 $('bpnone').textContent=bpItems.length?'该楼层暂无图纸':'暂无图纸，点击「上传图纸」添加';
 list.forEach(it=>{
  const tr=document.createElement('tr');tr.dataset.st=it.stored;
  if(it.stored===bpCur)tr.className='sel';
  tr.innerHTML='<td><input type="radio" name="bpick" '+(it.stored===bpCur?'checked':'')+'></td>'
   +'<td style="cursor:pointer">'+esc(it.name)+'</td>'
   +'<td style="cursor:pointer">'+(it.tag?esc(it.tag):'<span class="muted">-</span>')+'</td>'
   +'<td>'+bpKind(it.ext)+'</td><td>'+fmtSize(it.size)+'</td><td class="mono" style="font-size:12px">'+bpFmt(it.uploaded_at)+'</td>'
   +'<td><button class="ghost" style="padding:4px 9px;font-size:12px;margin:0" onclick="bpEdit(this)">编辑</button> '
   +'<button class="outline-danger" style="padding:4px 9px;font-size:12px" onclick="bpDelete(this)">删除</button></td>';
  tr.onclick=ev=>{if(ev.target.tagName!=='BUTTON'&&ev.target.tagName!=='INPUT')bpSelect(it.stored)};
  tb.appendChild(tr);
 });
}
function bpClear(){
 bpCur='';$('bpimg').style.display='none';$('bpcvs').style.display='none';
 $('bppdf').style.display='none';$('bppdf').src='about:blank';
 bpPdfNo=1;bpPdfTotal=1;bpPdfW=0;bpPdfH=0;bpScrollHome();
 if(bpPdfDoc){try{bpPdfDoc.destroy()}catch(e){};bpPdfDoc=null}
 $('bpph').style.display='block';$('bpph').innerHTML='尚未选择图纸<br>可从上方列表选择，或直接把文件拖到这里上传';
 $('bpinfo').textContent='';$('bpzoom').textContent='100%';$('bpopen').removeAttribute('href');
 bpSyncToolbar('none');
}
function bpSelect(stored){
 const it=bpItems.find(i=>i.stored===stored);if(!it)return;
 bpCur=stored;$('bpsel').value=stored;localStorage.setItem('bp_last',stored);
 $('bpinfo').textContent=(it.tag?('['+it.tag+'] '):'')+it.name+' · '+bpKind(it.ext)+' · '+fmtSize(it.size);
 $('bpopen').href='/bp?f='+stored;
 document.querySelectorAll('#bprows tr').forEach(tr=>tr.classList.toggle('sel',tr.dataset.st===stored));
 bpResize();
 if(it.ext==='pdf'){
  bpPdfOpen(stored);
 }else{
  if(bpPdfDoc){try{bpPdfDoc.destroy()}catch(e){};bpPdfDoc=null}
  $('bpcvs').style.display='none';
  $('bppdf').style.display='none';$('bppdf').src='about:blank';
  $('bpph').style.display='none';
  const img=$('bpimg');img.style.display='block';img.draggable=false;
  bpScale=1;bpScrollHome();bpLastFit='page';
  bpSyncToolbar('img');
  img.onload=()=>{bpResize();bpFit('page')};
  img.src='/bp?f='+stored;
 }
 fetch('/api/bp_last',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:stored})}).catch(()=>{});
}
// ---- PDF 页面内渲染（pdf.js）----
async function bpPdfOpen(stored){
 if(!window.pdfjsLib||!window.pdfjsLib.getDocument){return bpPdfFallback(stored,'未加载到 PDF 渲染组件')}
 try{
  if(bpPdfDoc){try{bpPdfDoc.destroy()}catch(e){};bpPdfDoc=null}
  $('bpimg').style.display='none';
  $('bppdf').style.display='none';$('bppdf').src='about:blank';
  $('bpcvs').style.display='none';
  $('bppageno').textContent='…';
  $('bpph').style.display='block';$('bpph').textContent='正在解析 PDF…';
  const doc=await window.pdfjsLib.getDocument({
   url:'/bp?f='+encodeURIComponent(stored),
   cMapUrl:'/static/pdfjs/cmaps/',cMapPacked:true,
   standardFontDataUrl:'/static/pdfjs/standard_fonts/'
  }).promise;
  bpPdfDoc=doc;bpPdfTotal=doc.numPages||1;bpPdfNo=1;
  const page=await doc.getPage(1);
  const vp=page.getViewport({scale:1});
  bpPdfW=vp.width;bpPdfH=vp.height;
  $('bpph').style.display='none';
  $('bpcvs').style.display='block';
  bpScale=1;bpScrollHome();bpLastFit='page';
  bpSyncToolbar('pdf');
  await bpPdfRender();
  bpFit('page');
 }catch(e){
  console.warn('pdf.js 渲染失败，降级为浏览器内置阅读器',e);
  bpPdfFallback(stored,'PDF 页面内渲染失败');
 }
}
function bpPdfFallback(stored,why){
 bpPdfW=0;bpPdfH=0;bpScrollHome();
 $('bpcvs').style.display='none';$('bpimg').style.display='none';$('bpph').style.display='none';
 const f=$('bppdf');f.style.display='block';
 f.src='/bp?f='+stored+'#view=Fit&toolbar=1&navpanes=0';
 $('bppdfhint').textContent=why+'，已切换为浏览器内置阅读器';
 bpLastFit='page';
 bpSyncToolbar('iframe');
}
async function bpPdfRender(){
 if(!bpPdfDoc||!bpPdfW)return;
 if(bpPdfBusy){bpPdfPending=true;return}
 bpPdfBusy=true;
 const target=bpScale;
 try{
  const page=await bpPdfDoc.getPage(bpPdfNo);
  const dpr=Math.min(2,window.devicePixelRatio||1);
  const rs=Math.max(0.4,Math.min(3,target*dpr));
  const vp=page.getViewport({scale:rs});
  const cvs=$('bpcvs');
  cvs.width=Math.max(1,Math.round(vp.width));
  cvs.height=Math.max(1,Math.round(vp.height));
  const ctx=cvs.getContext('2d');
  ctx.fillStyle='#fff';ctx.fillRect(0,0,cvs.width,cvs.height);
  await page.render({canvasContext:ctx,viewport:vp}).promise;
  bpApply();
 }catch(e){console.warn('PDF 渲染失败',e)}
 bpPdfBusy=false;
 if(bpPdfPending||bpScale!==target){bpPdfPending=false;bpPdfRender()}
}
function bpPdfSchedule(){
 if(bpModeNow()!=='pdf')return;
 clearTimeout(bpPdfTimer);
 bpPdfTimer=setTimeout(bpPdfRender,220);
}
async function bpPdfGo(n){
 if(!bpPdfDoc)return;
 n=Math.max(1,Math.min(bpPdfTotal,n));
 if(n===bpPdfNo)return;
 bpPdfNo=n;$('bppageno').textContent=bpPdfNo+' / '+bpPdfTotal;
 try{
  const page=await bpPdfDoc.getPage(n);
  const vp=page.getViewport({scale:1});
  bpPdfW=vp.width;bpPdfH=vp.height;
  await bpPdfRender();
  bpFit('page');
 }catch(e){console.warn('翻页失败',e)}
}
// 垫层内边距，必须与 CSS 里 #bppad 的 padding 一致
const BP_PAD=14;
function bpClamp(v,a,b){return v<a?a:(v>b?b:v)}
// ---- 滚动容器：平时就是浏览器页面，全屏时才退化成图纸区自己 ----
function bpFsEl(){return document.fullscreenElement||document.webkitFullscreenElement||null}
function bpIsFs(){return !!bpFsEl()}
function bpStageEl(){return $('bpstage')}
// 光标相对「滚动视口左上角」的偏移（页面滚动时=视口坐标；全屏时=相对图纸区）
function bpRel(x,y){
 const s=bpIsFs()?bpStageEl():null;
 if(!s)return [x,y];
 const r=s.getBoundingClientRect();return [x-r.left-s.clientLeft,y-r.top-s.clientTop];
}
// 内容左上角在「滚动内容坐标系」里的位置（与当前滚动量无关，缩放后要重新量）
function bpElemOff(){
 const el=bpActive();if(!el)return [0,0];
 const r=el.getBoundingClientRect();
 const s=bpIsFs()?bpStageEl():null;
 if(!s)return [r.left+window.scrollX,r.top+window.scrollY];
 const sr=s.getBoundingClientRect();
 return [r.left-sr.left-s.clientLeft+s.scrollLeft, r.top-sr.top-s.clientTop+s.scrollTop];
}
function bpCurScroll(){const s=bpIsFs()?bpStageEl():null;return s?[s.scrollLeft,s.scrollTop]:[window.scrollX,window.scrollY]}
function bpScrollTo(x,y){const s=bpIsFs()?bpStageEl():null;if(s){s.scrollLeft=x;s.scrollTop=y}else window.scrollTo(x,y)}
// 图纸可用的视口尺寸：非全屏=窗口留给图纸的高度（超出部分由页面滚动接管）；全屏=图纸区自身。
// 顶部位置必须用文档坐标（+scrollY），页面已经往下滚时 getBoundingClientRect 会给负数。
function bpView(){
 const st=bpStageEl();
 const w=st?st.clientWidth:document.documentElement.clientWidth;
 if(bpIsFs()&&st){const r=st.getBoundingClientRect();return [r.width,r.height]}
 const top=st?(st.getBoundingClientRect().top+window.scrollY):0;
 // 32 = 卡片下内边距 + 外边距 + 边框余量，保证「适应页面」时页面不出现滚动条
 return [w,Math.max(320,Math.round(window.innerHeight-top-32))];
}
// 图纸区在窗口里可见那一段的中心（按钮/键盘缩放以它为锚点）
function bpViewCenter(){
 const st=bpStageEl();
 if(!st)return [window.innerWidth/2,window.innerHeight/2];
 const r=st.getBoundingClientRect();
 if(bpIsFs())return [r.left+r.width/2,r.top+r.height/2];
 const l=Math.max(r.left,0), rt=Math.min(r.right,window.innerWidth);
 const t=Math.max(r.top,0), b=Math.min(r.bottom,window.innerHeight);
 return [l+Math.max(0,rt-l)/2, t+Math.max(0,b-t)/2];
}
// 回到图纸顶部（切换图纸 / 适应后调用）
function bpScrollHome(){
 const st=bpStageEl();if(!st)return;
 if(bpIsFs()){st.scrollLeft=0;st.scrollTop=0;return}
 const r=st.getBoundingClientRect();
 if(!r.height)return;
 window.scrollTo(window.scrollX,Math.max(0,Math.round(r.top+window.scrollY-8)));
}
// 只改显示尺寸（尺寸参与布局，页面据此长出滚动条）。不再用 transform——
// transform 不影响布局，滚动条永远出不来，内容超出就只能靠拖。
function bpApply(){
 const m=bpModeNow(),el=bpActive();
 if(el&&m!=='iframe'){
  const w=bpW(),h=bpH();
  if(w>0&&h>0){el.style.width=Math.round(w*bpScale)+'px';el.style.height=Math.round(h*bpScale)+'px'}
 }
 $('bpzoom').textContent=Math.round(bpScale*100)+'%';
}
// 以光标为锚点缩放到 ns：保证光标下那一点内容不跑掉。
// 内容缩到视口以内时滚动量被浏览器夹到 0，配合 #bppad 的 flex 自动回到居中。
function bpSetScale(ns,mx,my){
 ns=bpClamp(ns,0.05,16);
 if(!bpReady()){bpScale=ns;bpApply();return}
 const s0=bpScale;
 const [rx,ry]=bpRel(mx,my);              // 光标（相对滚动视口）
 const [c0x,c0y]=bpCurScroll();           // 当前滚动量
 const [e0x,e0y]=bpElemOff();             // 内容左上角（滚动内容坐标）
 const ux=(c0x+rx-e0x)/s0, uy=(c0y+ry-e0y)/s0;   // 光标下的内容点（图纸自身坐标）
 bpScale=ns;bpApply();
 const [e1x,e1y]=bpElemOff();             // 尺寸变了居中留白也变，必须重新量
 // 让内容点 u 仍然停在光标处：scroll + r = e1 + u*ns
 bpScrollTo(e1x+ux*ns-rx, e1y+uy*ns-ry);
}
function bpZoom(k,mx,my){
 if(!bpReady())return;
 if(mx===undefined){const c=bpViewCenter();mx=c[0];my=c[1]}   // 按钮/键盘：以可见区域中心为锚点
 bpSetScale(bpScale*k,mx,my);
 bpLastFit='free';bpPdfSchedule();
}
function bpFit(mode){
 bpLastFit=mode;
 if(bpModeNow()==='iframe'){
  const v=mode==='width'?'FitH':(mode==='one'?'FitV':'Fit');
  $('bppdf').src='/bp?f='+bpCur+'#view='+v+'&toolbar=1&navpanes=0';
  return;
 }
 if(!bpReady())return;
 const w=bpW(),h=bpH(),vw=bpView();
 const aw=Math.max(60,vw[0]-2*BP_PAD), ah=Math.max(60,vw[1]-2*BP_PAD);
 let s;
 if(mode==='width')s=aw/w;                          // 宽度贴满，纵向滚动翻看
 else if(mode==='one')s=1;                          // 原始像素，可滚动
 else s=Math.min(aw/w,ah/h);                        // 整页可见，不用滚
 bpScale=bpClamp(s,0.05,16);
 bpApply();
 bpScrollHome();
 bpPdfSchedule();
}
function openBpModal(){
 $('bpmodal').style.display='block';$('bpfile').value='';bpFile=null;
 $('bpdroptxt').textContent='点击选择文件，或把文件拖到这里';
 $('bpName').value='';$('bpTag').value=bpFilterTag||'';
 $('bpbar').style.display='none';$('bpbarin').style.width='0';
}
function closeBpModal(){$('bpmodal').style.display='none'}
function bpPickFile(inp){
 const f=inp.files&&inp.files[0];if(!f)return;
 bpFile=f;$('bpdroptxt').textContent=f.name+'（'+fmtSize(f.size)+'）';
 if(!$('bpName').value)$('bpName').value=f.name.replace(/[.][^.]+$/,'');
}
function bpSubmit(){
 const go=$('bpGo');if(go.disabled)return;
 const f=bpFile;if(!f)return alert('请先选择文件');
 const name=$('bpName').value.trim()||f.name.replace(/[.][^.]+$/,'');
 const tag=$('bpTag').value.trim();
 go.disabled=true;go.textContent='上传中...';
 $('bpbar').style.display='block';
 const fd=new FormData();fd.append('file',f,f.name);fd.append('name',name);fd.append('tag',tag);
 const xhr=new XMLHttpRequest();xhr.open('POST','/api/bp_upload');
 xhr.upload.onprogress=e=>{if(e.lengthComputable)$('bpbarin').style.width=Math.round(e.loaded/e.total*100)+'%'};
 xhr.onload=()=>{
  go.disabled=false;go.textContent='上传';
  let d={};try{d=JSON.parse(xhr.responseText||'{}')}catch(e){}
  if(xhr.status===200&&d.ok){closeBpModal();loadBp();setTimeout(()=>bpSelect(d.stored),400)}
  else{$('bpbar').style.display='none';alert(d.msg||('上传失败（HTTP '+xhr.status+'）'))}
 };
 xhr.onerror=()=>{go.disabled=false;go.textContent='上传';$('bpbar').style.display='none';alert('上传失败：网络错误或服务中断')};
 xhr.send(fd);
}
async function bpDelete(btn){
 const stored=btn.closest('tr').dataset.st;
 const it=bpItems.find(i=>i.stored===stored)||{};
 if(!confirm('确认删除图纸「'+(it.name||stored)+'」？删除后不可恢复！'))return;
 btn.disabled=true;
 const r=await fetch('/api/bp_delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:stored})});
 const d=await r.json().catch(()=>({}));
 btn.disabled=false;
 if(r.ok){if(bpCur===stored)bpClear();loadBp()}else alert(d.msg||'删除失败');
}
function bpEdit(btn){
 const stored=btn.closest('tr').dataset.st;
 const it=bpItems.find(i=>i.stored===stored);if(!it)return;
 bpEditStored=stored;
 $('bemeta').textContent=bpKind(it.ext)+' · '+fmtSize(it.size)+' · 上传于 '+bpFmt(it.uploaded_at);
 $('beName').value=it.name||'';
 $('beTag').value=it.tag||'';
 const box=$('beChips');box.innerHTML='';
 const tags=[...new Set(bpItems.map(i=>i.tag).filter(Boolean))];
 const other=tags.filter(t=>t!==(it.tag||''));
 if(other.length){
  other.forEach(t=>{const s=document.createElement('span');s.textContent=t;s.title='点击填入该楼层';
   s.onclick=()=>{$('beTag').value=t};box.appendChild(s)});
 }else{
  const e=document.createElement('span');e.textContent='暂无其他楼层标签';
  e.style.cssText='cursor:default;color:#8a8f99;background:#f2f4f8';
  box.appendChild(e);
 }
 const c=document.createElement('span');c.textContent='清除标签';c.title='清空该图纸的楼层标签';
 c.style.cssText='background:#f7ecec;color:#c0392b';
 c.onclick=()=>{$('beTag').value=''};box.appendChild(c);
 $('bpedit').style.display='block';
 setTimeout(()=>$('beName').focus(),60);
}
function closeBpEdit(){$('bpedit').style.display='none'}
async function bpEditSubmit(){
 const go=$('beGo');if(go.disabled)return;
 const name=$('beName').value.trim();
 if(!name)return alert('图纸名称不能为空');
 go.disabled=true;go.textContent='保存中...';
 const r=await fetch('/api/bp_update',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({id:bpEditStored,name:name,tag:$('beTag').value.trim()})});
 const d=await r.json().catch(()=>({}));
 go.disabled=false;go.textContent='保存';
 if(r.ok){closeBpEdit();loadBp()}else alert(d.msg||'修改失败');
}
function bpInitStage(){
 const stage=$('bpstage');
 // 滚轮=原生滚动（上下翻看图纸），只有按住 Ctrl/⌘ 才缩放，且以光标为锚点。
 // 不能再无脑 preventDefault——那样滚轮被缩放独占，就永远滚不到图纸下半部分
 stage.addEventListener('wheel',e=>{
  if(!bpReady())return;
  if(!(e.ctrlKey||e.metaKey))return;
  e.preventDefault();
  const r=stage.getBoundingClientRect();
  bpZoom(e.deltaY<0?1.12:1/1.12, e.clientX-r.left, e.clientY-r.top);
 },{passive:false});
 // 按住拖动=平移，直接改滚动位置（页面或图纸区）：拖到边界自然停住，不会把图纸拖出视野外
 stage.addEventListener('mousedown',e=>{
  if(!bpReady()||e.button!==0)return;
  const r=stage.getBoundingClientRect();
  if(bpIsFs()&&(e.clientX>r.left+stage.clientLeft+stage.clientWidth||e.clientY>r.top+stage.clientTop+stage.clientHeight))return; // 点在滚动条上，交给浏览器
  const s=bpCurScroll();
  bpDrag={x:e.clientX,y:e.clientY,sx:s[0],sy:s[1]};
  stage.classList.add('grabbing');e.preventDefault();
 });
 window.addEventListener('mousemove',e=>{
  if(!bpDrag)return;
  bpScrollTo(bpDrag.sx-(e.clientX-bpDrag.x),bpDrag.sy-(e.clientY-bpDrag.y));
 });
 window.addEventListener('mouseup',()=>{if(bpDrag){bpDrag=null;$('bpstage').classList.remove('grabbing')}});
 stage.addEventListener('touchstart',e=>{
  if(!bpReady()||e.touches.length!==1)return;
  const t=e.touches[0],s=bpCurScroll();
  bpDrag={x:t.clientX,y:t.clientY,sx:s[0],sy:s[1]};
 },{passive:true});
 stage.addEventListener('touchmove',e=>{
  if(!bpDrag||e.touches.length!==1)return;
  const t=e.touches[0];
  bpScrollTo(bpDrag.sx-(t.clientX-bpDrag.x),bpDrag.sy-(t.clientY-bpDrag.y));
  e.preventDefault();
 },{passive:false});
 stage.addEventListener('touchend',()=>{bpDrag=null});
 stage.addEventListener('dblclick',()=>{if(bpReady())bpFit(bpScale<0.999?'one':'page')});
 document.addEventListener('keydown',e=>{
  if($('vBp').style.display==='none')return;
  if(e.target&&/INPUT|TEXTAREA|SELECT/.test(e.target.tagName))return;
  if(bpModeNow()==='pdf'&&bpPdfTotal>1){
   if(e.key==='PageDown'||e.key==='ArrowRight'){bpPdfGo(bpPdfNo+1);return e.preventDefault()}
   if(e.key==='PageUp'||e.key==='ArrowLeft'){bpPdfGo(bpPdfNo-1);return e.preventDefault()}
  }
  if(!bpReady())return;
  if(e.key==='+'||e.key==='=')bpZoom(1.25);
  else if(e.key==='-'||e.key==='_')bpZoom(1/1.25);
  else if(e.key==='0')bpFit('page');
  else if(e.key==='1')bpFit('one');
  else return;
  e.preventDefault();
 });
window.addEventListener('resize',()=>{
 if($('vBp').style.display==='none')return;
 const vp=bpView();
 // 视口没实质变化就别动：否则滚动图纸时地址栏伸缩也会把视图弹回顶部
 if(Math.abs(vp[0]-bpLastVp[0])<2&&Math.abs(vp[1]-bpLastVp[1])<2)return;
 bpLastVp=vp;
 const auto=(bpLastFit==='page'||bpLastFit==='width');
 if(auto&&bpReady())bpFit(bpLastFit);
});
 ['beName','beTag'].forEach(id=>{const el=$(id);if(el)el.addEventListener('keydown',e=>{if(e.key==='Enter')bpEditSubmit()})});
 ['dragenter','dragover'].forEach(ev=>stage.addEventListener(ev,e=>{e.preventDefault();stage.classList.add('drag')}));
 ['dragleave','drop'].forEach(ev=>stage.addEventListener(ev,e=>{e.preventDefault();stage.classList.remove('drag')}));
 stage.addEventListener('drop',e=>{
  const f=e.dataTransfer&&e.dataTransfer.files&&e.dataTransfer.files[0];if(!f)return;
  openBpModal();bpFile=f;$('bpdroptxt').textContent=f.name+'（'+fmtSize(f.size)+'）';
  $('bpName').value=f.name.replace(/[.][^.]+$/,'');
 });
}
// pdf.js worker（本地托管，内网不能走 CDN）；组件缺失时 PDF 会自动降级为浏览器内置阅读器
if(window.pdfjsLib&&window.pdfjsLib.GlobalWorkerOptions){
 try{window.pdfjsLib.GlobalWorkerOptions.workerSrc='/static/pdfjs/pdf.worker.min.js'}catch(e){}
}
bpInitStage();
me();
</script>
</body></html>"""


# 未登录时只下发这一页：导航/标签/各页面结构都不出现在 HTML 源码里，
# 避免「不登录也能看出系统有哪些页面」（连 view-source 都看不到）。
LOGIN_PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>无线设备审计平台</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","Segoe UI",sans-serif;background:#f5f7fa;color:#2c3e50;min-height:100vh}
.banner{background:linear-gradient(135deg,#1a1a2e,#16213e);color:#fff;padding:16px 28px}
.banner h1{font-size:17px;font-weight:600}
.card{background:#fff;border-radius:8px;padding:22px 24px;box-shadow:0 1px 3px rgba(0,0,0,.06);max-width:360px;margin:80px auto}
.card h3{font-size:15px;margin-bottom:14px}
input[type=password]{width:100%;padding:10px;border:1px solid #d5d9e2;border-radius:6px;font-size:14px}
button{width:100%;margin-top:14px;padding:10px;border:0;border-radius:6px;background:#4a6cf7;color:#fff;font-size:14px;cursor:pointer}
button:disabled{opacity:.6;cursor:not-allowed}
.err{color:#dc3545;font-size:13px;margin-top:8px;display:none}
</style></head>
<body>
<div class="banner"><h1>无线设备审计平台</h1></div>
<div class="card">
 <h3>登录</h3>
 <input type="password" id="pwd" placeholder="访问口令" autocomplete="current-password"
        onkeydown="if(event.key==='Enter')go()">
 <div class="err" id="lerr"></div>
 <button id="btn" onclick="go()">登 录</button>
</div>
<script>
var $=function(id){return document.getElementById(id)};
async function go(){
 var b=$('btn');if(b.disabled)return;
 $('lerr').style.display='none';b.disabled=true;b.textContent='登录中...';
 try{
  var r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({password:$('pwd').value})});
  if(r.ok){location.reload();return}
  var d=await r.json().catch(function(){return{}});
  $('lerr').textContent=d.msg||'口令错误';$('lerr').style.display='block';
 }catch(e){$('lerr').textContent='网络错误，请稍后重试';$('lerr').style.display='block'}
 b.disabled=false;b.textContent='登 录';
}
setTimeout(function(){$('pwd').focus()},60);
</script>
</body></html>"""


# ---------------- HTTP Handler ----------------
class AuditWebHandler(BaseHTTPRequestHandler):
    server_version = "AuditWeb/1.0"

    # ---- 基础输出 ----
    def _secure_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "same-origin")

    def _send_html(self, html: str, code: int = 200, extra=None):
        body = html.encode("utf-8")
        self.send_response(code)
        self._secure_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code: int = 200, extra=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._secure_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, filename: str, attachment: bool):
        ext = filename.rsplit(".", 1)[-1]
        try:
            with open_report(REPORT_DIR, filename) as f:
                body = f.read()
        except FileNotFoundError:
            return self._send_json({"msg": "文件不存在"}, 404)
        except (ValueError, OSError):
            return self._send_json({"msg": "非法路径"}, 403)
        self.send_response(200)
        self._secure_headers()
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        disp = "attachment" if attachment else "inline"
        self.send_header("Content-Disposition", f'{disp}; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, rel: str):
        """发送 static/ 下的静态资源（pdf.js、cmap、字体）：只读、无需登录、严格白名单"""
        root = os.path.realpath(STATIC_DIR)
        path = os.path.realpath(os.path.join(root, rel))
        if not path.startswith(root + os.sep):
            return self._send_json({"msg": "非法路径"}, 403)
        if not os.path.isfile(path):
            return self._send_json({"msg": "资源不存在"}, 404)
        ctype = STATIC_EXT.get(os.path.splitext(path)[1].lower())
        if not ctype:
            return self._send_json({"msg": "资源类型不允许"}, 403)
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self._secure_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "private, max-age=86400")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_bp_file(self, stored: str, attachment: bool = False, display: str = ""):
        """发送图纸文件：支持 Range 分片（大PDF在浏览器阅读器里可秒开、可跳页）"""
        from urllib.parse import quote
        path = _bp_path(stored)
        if not path:
            return self._send_json({"msg": "文件名非法"}, 400)
        if not os.path.isfile(path):
            return self._send_json({"msg": "图纸不存在"}, 404)
        ext = stored.rsplit(".", 1)[-1].lower()
        ctype = BP_ALLOWED.get(ext, "application/octet-stream")
        size = os.path.getsize(path)
        start, end, code = 0, size - 1, 200
        m = re.match(r"^bytes=(\d*)-(\d*)$", (self.headers.get("Range") or "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            else:
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self._secure_headers()
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        fname = re.sub(r'[\r\n"]', "_", (display or stored))[:120]
        self.send_response(code)
        self._secure_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=600")
        self.send_header("Content-Disposition",
                         "%s; filename=\"%s\"; filename*=UTF-8''%s"
                         % ("attachment" if attachment else "inline", stored, quote(fname)))
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                buf = f.read(min(262144, remaining))
                if not buf:
                    break
                self.wfile.write(buf)
                remaining -= len(buf)

    def _json_body(self, limit: int = 8192):
        try:
            length = min(int(self.headers.get("Content-Length", 0)), limit)
            data = json.loads(self.rfile.read(length) or b"{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return None

    # ---- 鉴权 ----
    def _sid(self) -> str:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            part = part.strip()
            if part.startswith("sid="):
                return part[4:]
        return ""

    def _authed(self) -> bool:
        return check_session(self._sid())

    def _client_ip(self) -> str:
        return self.client_address[0]

    # ---- 路由 ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            # 登录后才有完整界面；未登录只给一个纯登录页，连导航都看不到
            html = PAGE if self._authed() else LOGIN_PAGE
            return self._send_html(html, extra={"Cache-Control": "no-store"})

        if path.startswith("/static/"):
            m = _STATIC_RE.match(path)
            return self._send_static(m.group(1)) if m else self._send_json({"msg": "非法路径"}, 403)

        if path == "/api/me":
            return self._send_json({"ok": True} if self._authed() else {"ok": False},
                                   200 if self._authed() else 401)

        if path == "/api/health":
            if not self._authed():
                return self._send_json({"ok": False}, 401)
            state = get_runner().status()
            return self._send_json({"process_ok": True, "data_available": state.get("data_available", False),
                                    "freshness": state.get("freshness"), "error_code": state.get("error_code")})

        if path == "/api/dates":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            return self._send_json({"dates": list_dates()})

        if path == "/api/reports":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            date = (qs.get("date") or [""])[0]
            if not DATE_RE.match(date):
                return self._send_json({"msg": "日期格式非法"}, 400)
            return self._send_json({"reports": list_reports(date)})

        if path == "/api/latest_risky":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            return self._send_json(latest_risky())

        if path == "/api/user_devices":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            if not UD_ENABLED:
                return self._send_json({"ok": False, "msg": "用户设备统计已关闭"}, 200)
            # 只当查询键用（归一化后查字典），不进 SQL；长度截断即可
            name = "".join(ch for ch in (qs.get("name") or [""])[0][:128] if ch >= " ")
            idx, err = user_index(force=(qs.get("refresh") or ["0"])[0] == "1")
            if err and not idx:
                return self._send_json({"ok": False, "msg": "数据库查询失败：" + err,
                                        "items": [], "count": 0}, 200)
            key = norm_user(name)
            ent = idx.get(key) if key else None
            items = list(ent["items"]) if ent else []
            return self._send_json({"ok": True, "user": (ent or {}).get("name") or name,
                                    "key": key, "count": len(items), "items": items,
                                    "window_minutes": UD_MINUTES, "essid": UD_ESSID,
                                    "ud": ud_stats(),
                                    "synced_at": int(_UD_CACHE["at"] or 0)})

        if path == "/api/blacklist":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            force = (qs.get("refresh") or ["0"])[0] == "1"
            return self._handle_blacklist_query(force=force)

        if path == "/api/oplog":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            try:
                limit = int((qs.get("limit") or ["200"])[0])
            except ValueError:
                limit = 200
            return self._send_json({"ok": True, "items": load_oplog(limit)})

        if path == "/api/whitelist":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            items = load_whitelist()
            return self._send_json({"ok": True, "items": items,
                                    "enabled": WL_ENABLED, "count": len(items)})

        if path == "/api/run_status":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            return self._send_json(get_runner().status())

        if path == "/report":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            filename = (qs.get("file") or [""])[0]
            if not parse_report_name(filename):
                return self._send_json({"msg": "文件名非法"}, 400)
            dl = (qs.get("dl") or ["0"])[0] == "1"
            return self._send_file(filename, attachment=dl)

        if path == "/api/blueprints":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            return self._send_json(bp_list())

        if path == "/bp":
            if not self._authed():
                return self._send_json({"msg": "未登录或会话过期"}, 401)
            stored = (qs.get("f") or [""])[0]
            item = next((i for i in load_bp_index() if i.get("stored") == stored), {})
            dl = (qs.get("dl") or ["0"])[0] == "1"
            return self._send_bp_file(stored, attachment=dl, display=item.get("name") or stored)

        return self._send_json({"msg": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/login":
            return self._handle_login()
        if parsed.path == "/api/logout":
            destroy_session(self._sid())
            return self._send_json({"ok": True})
        if parsed.path == "/api/run":
            return self._handle_run()
        if parsed.path == "/api/delete":
            return self._handle_delete()
        if parsed.path == "/api/block":
            return self._handle_block(remove=False)
        if parsed.path == "/api/unblock":
            return self._handle_block(remove=True)
        if parsed.path == "/api/whitelist_add":
            return self._handle_whitelist_add()
        if parsed.path == "/api/whitelist_delete":
            return self._handle_whitelist_delete()
        if parsed.path == "/api/bp_upload":
            return self._handle_bp_upload()
        if parsed.path == "/api/bp_update":
            return self._handle_bp_update()
        if parsed.path == "/api/bp_delete":
            return self._handle_bp_delete()
        if parsed.path == "/api/bp_last":
            return self._handle_bp_last()
        return self._send_json({"msg": "not found"}, 404)

    # ---- 点位图接口 ----
    def _bp_pick(self, stored: str):
        """按存储名校验并返回索引项"""
        if not BP_STORED_RE.match(stored or ""):
            return None
        return next((i for i in load_bp_index() if i.get("stored") == stored), None)

    def _handle_bp_upload(self):
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        if not _BP_CFG.get("enabled", True):
            return self._send_json({"msg": "点位图功能未开启"}, 503)
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length <= 0:
            return self._send_json({"msg": "请求体为空"}, 400)
        if length > BP_MAX_BYTES + 1024 * 1024:
            return self._send_json({"msg": "文件超过 %d MB 上限" % (BP_MAX_BYTES // 1048576)}, 413)
        parts, remaining = [], length
        while remaining > 0:
            chunk = self.rfile.read(min(1048576, remaining))
            if not chunk:
                break
            parts.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(parts)
        del parts
        fields, files = parse_multipart(raw, self.headers.get("Content-Type", ""))
        del raw
        up = files.get("file") or {}
        data = up.get("data") or b""
        orig = (up.get("filename") or "").strip()
        ext = orig.rsplit(".", 1)[-1].lower() if "." in orig else ""
        if not data:
            return self._send_json({"msg": "未收到文件内容"}, 400)
        if ext not in BP_ALLOWED:
            return self._send_json({"msg": "仅支持 PDF / PNG / JPG / GIF / WEBP / BMP"}, 400)
        if len(data) > BP_MAX_BYTES:
            return self._send_json({"msg": "文件超过 %d MB 上限" % (BP_MAX_BYTES // 1048576)}, 413)
        if not bp_magic_ok(data, ext):
            return self._send_json({"msg": "文件内容与扩展名不符，已拒绝上传"}, 400)
        stored = "bp_%s.%s" % (secrets.token_hex(8), ext)
        _bp_dir()
        with open(os.path.join(BP_DIR, stored), "wb") as f:
            f.write(data)
        name = (fields.get("name") or "").strip()[:80] or orig.rsplit(".", 1)[0][:80] or "未命名图纸"
        tag = (fields.get("tag") or "").strip()[:30]
        item = {"stored": stored, "name": name, "tag": tag, "ext": ext,
                "size": len(data), "uploaded_at": int(time.time()),
                "uploader_ip": self._client_ip()}
        items = load_bp_index()
        items.append(item)
        save_bp_index(items)
        write_oplog("bp_upload", self._client_ip(),
                    "上传图纸：%s（楼层: %s，%.1f MB）" % (name, tag or "无", len(data) / 1048576))
        logger.info("图纸上传: %s -> %s (%d bytes)", orig or "-", stored, len(data))
        return self._send_json({"ok": True, "stored": stored, "item": item})

    def _handle_bp_update(self):
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        body = self._json_body()
        if body is None:
            return self._send_json({"msg": "请求格式错误"}, 400)
        stored = body.get("id", "")
        items = load_bp_index()
        hit = next((i for i in items if i.get("stored") == stored), None)
        if not hit:
            return self._send_json({"msg": "图纸不存在"}, 404)
        new_name = (body.get("name") or "").strip()[:80]
        if new_name:
            hit["name"] = new_name
        if body.get("tag") is not None:
            hit["tag"] = str(body.get("tag")).strip()[:30]
        save_bp_index(items)
        write_oplog("bp_update", self._client_ip(),
                    "修改图纸：%s（楼层: %s）" % (hit.get("name"), hit.get("tag") or "无"))
        return self._send_json({"ok": True, "item": hit})

    def _handle_bp_delete(self):
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        body = self._json_body()
        if body is None:
            return self._send_json({"msg": "请求格式错误"}, 400)
        stored = body.get("id", "")
        hit = self._bp_pick(stored)
        if not hit:
            return self._send_json({"msg": "图纸不存在"}, 404)
        path = _bp_path(stored)
        if path and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError as e:
                return self._send_json({"msg": "删除文件失败: %s" % e}, 500)
        save_bp_index([i for i in load_bp_index() if i.get("stored") != stored])
        if bp_get_last() == stored:
            bp_set_last("")
        write_oplog("bp_delete", self._client_ip(), "删除图纸：%s" % hit.get("name"))
        return self._send_json({"ok": True})

    def _handle_bp_last(self):
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        body = self._json_body()
        stored = (body or {}).get("id", "")
        if not BP_STORED_RE.match(stored or ""):
            return self._send_json({"msg": "参数非法"}, 400)
        bp_set_last(stored)
        return self._send_json({"ok": True})

    def _handle_blacklist_query(self, force: bool = False):
        """黑名单查询：默认读缓存（缺失/过期自动同步），refresh=1 实时同步"""
        if not config.ARUBA_CONFIG.get("enabled"):
            return self._send_json({"ok": False, "msg": "ARUBA_CONFIG.enabled 未开启"}, 503)
        cache = load_bl_cache()
        if not force:
            ttl = int(config.ARUBA_CONFIG.get("cache_hours", 24)) * 3600
            if cache and time.time() - cache.get("synced_at", 0) < ttl:
                return self._send_json({"ok": True, "items": merge_bl_notes(cache.get("items", [])),
                                        "synced_at": cache.get("synced_at"), "source": "cache"})
        try:
            items, ts = sync_blacklist()
            return self._send_json({"ok": True, "items": merge_bl_notes(items),
                                    "synced_at": ts, "source": "live"})
        except Exception as e:
            logger.error("黑名单查询失败: %s", e)
            if cache:
                return self._send_json({"ok": True, "items": merge_bl_notes(cache.get("items", [])),
                                        "synced_at": cache.get("synced_at"), "source": "cache",
                                        "msg": f"实时同步失败，展示的是缓存数据: {e}"})
            return self._send_json({"ok": False, "msg": f"控制器查询失败: {e}"}, 502)

    def _handle_block(self, remove: bool):
        """拉黑/解除拉黑：blmgr add/remove-blacklist-client <MAC>，MAC强校验防注入"""
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        if not getattr(config, 'CONTROLLER_WRITES_ENABLED', False):
            return self._send_json({"ok": False, "error_code": "CONTROLLER_WRITES_DISABLED",
                                    "msg": "控制器写操作未启用；授权读取与缓存同步保留"}, 503)
        if not config.ARUBA_CONFIG.get("enabled"):
            return self._send_json({"msg": "ARUBA_CONFIG.enabled 未开启"}, 503)
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 4096)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send_json({"msg": "请求格式错误"}, 400)
        from modules.aruba_blocker import normalize_mac, ArubaBlocker
        try:
            mac = normalize_mac(body.get("mac", ""))
        except ValueError as e:
            return self._send_json({"msg": str(e)}, 400)
        action = "解除拉黑" if remove else "拉黑"
        try:
            with ArubaBlocker(_block_cfg()) as ab:
                if remove:
                    ab.remove_blacklist(mac)
                else:
                    ab.add_blacklist(mac)
        except Exception as e:
            logger.error("黑名单%s失败 %s: %s", action, mac, e)
            write_oplog("unblock" if remove else "block", self._client_ip(),
                        f"{action} {mac} 失败: {e}", ok=False)
            return self._send_json({"msg": f"控制器操作失败: {e}"}, 502)
        logger.info("黑名单%s成功: %s (来源IP %s)", action, mac, self._client_ip())
        # 维护本地拉黑备注：拉黑时记录(用户名/IP/时间)，解除时删除
        try:
            notes = load_bl_notes()
            if remove:
                notes.pop(mac, None)
            else:
                note_text = str(body.get("note", "") or "").strip()[:100]  # 手动拉黑时的自由备注
                if not note_text and body.get("manual"):
                    note_text = "手动拉黑"
                notes[mac] = {
                    "user": str(body.get("name", "") or "").strip(),
                    "ip": str(body.get("dev_ip", "") or "").strip(),
                    "note": note_text,
                    "time": time.strftime("%Y-%m-%d %H:%M"),
                }
            save_bl_notes(notes)
        except Exception as e:
            logger.warning("拉黑备注维护失败: %s", e)
        write_oplog("unblock" if remove else "block", self._client_ip(), f"{action} {mac}")
        threading.Thread(target=_async_sync, daemon=True).start()  # 异步刷新黑名单缓存
        return self._send_json({"ok": True, "mac": mac, "msg": f"{action}指令已下发成功"})

    def _handle_whitelist_add(self):
        """加白：type=user|mac，value=用户名|MAC。命中后该设备/用户名不再出现在风险报告。"""
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        if not WL_ENABLED:
            return self._send_json({"msg": "白名单功能未开启"}, 503)
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 4096)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send_json({"msg": "请求格式错误"}, 400)
        typ = str(body.get("type", "") or "").strip().lower()
        value = "".join(ch for ch in str(body.get("value", "") or "") if ch >= " ").strip()
        note = "".join(ch for ch in str(body.get("note", "") or "") if ch >= " ").strip()[:100]
        if typ not in ("user", "mac"):
            return self._send_json({"msg": "type 必须是 user 或 mac"}, 400)
        if not value:
            return self._send_json({"msg": "value 不能为空"}, 400)
        if len(value) > 128:
            return self._send_json({"msg": "value 过长（>128）"}, 400)
        if typ == "mac":
            m = norm_mac_key(value)
            if len(m) != 12:
                return self._send_json({"msg": "MAC 格式不正确，应为 aa:bb:cc:dd:ee:ff"}, 400)
            value = ":".join(m[i:i + 2] for i in range(0, 12, 2))
        else:
            value = norm_user(value) or value   # user 归一化后存储，列表展示干净统一
        with WL_LOCK:
            items = load_whitelist()
            key = _wl_key(typ, value)
            if any(_wl_key(it.get("type", ""), it.get("value", "")) == key for it in items):
                return self._send_json({"ok": True, "msg": "已存在，无需重复添加"})
            if len(items) >= WL_MAX:
                return self._send_json({"msg": f"白名单已达上限 {WL_MAX} 条"}, 400)
            items.append({"type": typ, "value": value, "note": note or "",
                          "time": time.strftime("%Y-%m-%d %H:%M")})
            save_whitelist(items)
        label = ("用户名 " + value) if typ == "user" else ("设备 " + value)
        write_oplog("wl_add", self._client_ip(), f"加白：{label}")
        return self._send_json({"ok": True, "msg": "已加白：" + label})

    def _handle_whitelist_delete(self):
        """删除白名单条目：type + value 定位。"""
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 4096)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send_json({"msg": "请求格式错误"}, 400)
        typ = str(body.get("type", "") or "").strip().lower()
        value = str(body.get("value", "") or "").strip()
        if typ not in ("user", "mac") or not value:
            return self._send_json({"msg": "type/value 非法"}, 400)
        with WL_LOCK:
            items = load_whitelist()
            key = _wl_key(typ, value)
            kept = [it for it in items
                    if _wl_key(it.get("type", ""), it.get("value", "")) != key]
            if len(kept) == len(items):
                return self._send_json({"ok": False, "msg": "未找到该白名单条目"}, 404)
            save_whitelist(kept)
        label = ("用户名 " + value) if typ == "user" else ("设备 " + value)
        write_oplog("wl_del", self._client_ip(), f"删除白名单：{label}")
        return self._send_json({"ok": True, "msg": "已删除白名单：" + label})

    def _handle_run(self):
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        result, code = get_runner().start("manual")
        if result.get("accepted"):
            invalidate_user_index()
            write_oplog("run", self._client_ip(), "手动审计已接受，最终结果以持久状态为准")
        return self._send_json(result, code)

    def _handle_delete(self):
        """Delete explicitly selected reports and return the actual file outcomes."""
        if not self._authed():
            return self._send_json({"msg": "未登录或会话过期"}, 401)
        from report_actions import delete_reports
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 65536:
                raise ValueError("请求格式错误")
            body = json.loads(self.rfile.read(length))
            result = delete_reports(REPORT_DIR, body)
        except (ValueError, TypeError):
            return self._send_json({"ok": False, "msg": "报告选择或日期格式不正确"}, 400)
        except OSError:
            return self._send_json({"ok": False, "msg": "报告目录不可操作，请检查目录权限"}, 500)
        if result["deleted"]:
            invalidate_user_index()
            write_oplog("report_delete", self._client_ip(), f"删除 {len(result['deleted'])} 个报告文件")
            logger.info("已删除 %d 个报告文件", len(result["deleted"]))
        return self._send_json(result)

    def _handle_login(self):
        ip = self._client_ip()
        allowed, msg = check_login_allowed(ip)
        if not allowed:
            write_oplog("login_fail", ip, f"尝试登录被拒绝（锁定中）: {msg}", ok=False)
            return self._send_json({"msg": msg}, 429)
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 4096)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send_json({"msg": "请求格式错误"}, 400)
        password = str(body.get("password", ""))
        if hmac.compare_digest(password, WEB.get("password", "")):
            record_login_ok(ip)
            write_oplog("login_ok", ip, "登录成功")
            token = create_session()
            # P2-14：走 HTTPS（或反向代理声明了 X-Forwarded-Proto: https）时给 Cookie 加 Secure，
            # 纯 HTTP 直连不加 —— 否则浏览器会直接丢弃 Cookie 导致登录态失效。
            _fw = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            _secure = "; Secure" if _fw == "https" else ""
            cookie = (f"sid={token}; HttpOnly; SameSite=Strict; Path=/{_secure}; "
                      f"Max-Age={int(WEB.get('session_hours', 12) * 3600)}")
            return self._send_json({"ok": True}, 200, {"Set-Cookie": cookie})
        record_login_fail(ip)
        write_oplog("login_fail", ip, "口令错误", ok=False)
        return self._send_json({"msg": "口令错误"}, 403)

    def log_message(self, fmt, *args):
        # Do not place query strings, usernames, source addresses, or cookies in access logs.
        logger.info("HTTP request completed")


def main():
    host = WEB.get("host", "0.0.0.0")  # P3-9：默认监听全部地址，容器内外均可；需要绑定时由 WLAN_HOST 指定
    port = int(WEB.get("port", 8899))
    os.makedirs(REPORT_DIR, exist_ok=True)
    if config.ARUBA_CONFIG.get("enabled"):
        threading.Thread(target=bl_daily_sync_loop, daemon=True).start()
        logger.info("黑名单每日同步线程已启动 (查询控制器: %s, 拉黑控制器: %s)",
                    config.ARUBA_CONFIG.get("query_host"), config.ARUBA_CONFIG.get("block_host"))
    get_runner().start_scheduler()
    server = ThreadingHTTPServer((host, port), AuditWebHandler)
    logger.info(f"报告前端已启动: http://{host}:{port}  (报告目录: {REPORT_DIR})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.debug("忽略非关键异常", exc_info=True)


if __name__ == "__main__":
    main()

