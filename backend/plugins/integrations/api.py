"""网络设备统一视图 与 无线审计 的适配层。

两个系统原本是独立服务（FastAPI 8900 / 标准库 http.server 8899），
各自有登录体系。这里不重写它们的业务逻辑，只做两件事：

1. 统一视图：服务端登录换取 token 并缓存，转发查询，前端只跟本系统鉴权；
2. 无线审计：直接读它产出的 JSON/CSV（同一份数据源），避开第二套登录。

这样两个页面并入本系统后是"一个登录、一套 UI"，原有服务仍可独立访问作为兜底。
"""
import csv
import json
import logging
import os
import re
import stat
from contextlib import contextmanager
import threading
import time
from datetime import datetime

import requests
from django.conf import settings
from django.core.cache import cache
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from core.exceptions import BizError
from core.permissions import RBACPermission
from core.response import ok
from .wlan_reports import paginate_reports, summarize_evidence

TOKEN_CACHE_KEY = "integration:netview:token"
TIMEOUT = 12
COLLECT_TIMEOUT = 900  # 立即采集在后台线程里跑，给足 15 分钟
COLLECT_FLAG_TTL = 900
logger = logging.getLogger("netops")
REPORT_RE = re.compile(r"report_([0-9]{8})_?([0-9]{6})\.(html|pdf|csv)")


def norm_user(value):
    """用户名归一化：去掉域前缀（DOMAIN\\user、DOMAIN/user）与邮箱后缀（user@domain）。

    DOMAIN\\user / domain.com/user / user@domain.com / User
    统一成 user。与审计服务的 norm_user 保持同一口径，否则白名单匹配不上。
    """
    text = str(value or "").strip()
    if "\\" in text:
        text = text.rsplit("\\", 1)[-1]
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    if "@" in text:
        text = text.split("@", 1)[0]
    return text.strip().lower()


# ---------------------------------------------------------------- 统一视图
def _netview_token(force=False):
    if not force:
        cached = cache.get(TOKEN_CACHE_KEY)
        if cached:
            return cached
    base = settings.NETVIEW_BASE_URL.rstrip("/")
    try:
        resp = requests.post(
            f"{base}/api/auth/login",
            json={"username": settings.NETVIEW_USERNAME, "password": settings.NETVIEW_PASSWORD},
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise BizError(f"统一视图服务不可达：{exc}")
    if resp.status_code != 200:
        raise BizError(f"统一视图登录失败：{resp.text[:120]}")
    token = resp.json().get("access_token")
    if not token:
        raise BizError("统一视图未返回 token")
    cache.set(TOKEN_CACHE_KEY, token, 1500)
    return token


def _netview_get(path, params=None, retry=True):
    base = settings.NETVIEW_BASE_URL.rstrip("/")
    token = _netview_token()
    try:
        resp = requests.get(f"{base}{path}", params=params or {}, timeout=TIMEOUT,
                            headers={"Authorization": f"Bearer {token}"})
    except requests.RequestException as exc:
        raise BizError(f"统一视图服务不可达：{exc}")
    if resp.status_code == 401 and retry:
        _netview_token(force=True)
        return _netview_get(path, params, retry=False)
    if resp.status_code >= 400:
        raise BizError(f"统一视图接口异常：{resp.status_code} {resp.text[:120]}")
    try:
        return resp.json()
    except ValueError:
        raise BizError("统一视图返回了非 JSON 数据（服务可能正在重启或负载过高）")


def _netview_post(path, payload=None, timeout=TIMEOUT, retry=True):
    base = settings.NETVIEW_BASE_URL.rstrip("/")
    token = _netview_token()
    try:
        resp = requests.post(f"{base}{path}", json=payload or {}, timeout=timeout,
                             headers={"Authorization": f"Bearer {token}"})
    except requests.Timeout:
        raise BizError("采集仍未返回，请稍后在页面上刷新查看结果")
    except requests.RequestException as exc:
        raise BizError(f"统一视图服务不可达：{exc}")
    if resp.status_code == 401 and retry:
        _netview_token(force=True)
        return _netview_post(path, payload, timeout, retry=False)
    if resp.status_code >= 400:
        raise BizError(f"统一视图接口异常：{resp.status_code} {resp.text[:120]}")
    try:
        return resp.json()
    except ValueError:
        return {}


class NetviewBaseView(APIView):
    """统一视图接口基类。

    默认走 RBAC 接口权限（菜单按钮 → 正则+方法），只有纯聚合只读接口才放开给
    所有登录用户（首页要展示在线会话总数，避免无该菜单权限的人看到一堆零）。
    """

    permission_classes = [IsAuthenticated, RBACPermission]
    permission_scope = None


# 一次最多取的记录数：前端「全部」按全量渲染，超过这个量级既不实用也会拖慢浏览器
NETVIEW_MAX_ITEMS = 5000
# 排序/过滤在本地做，短缓存挡住连续点表头带来的重复上游查询
NETVIEW_LIST_TTL = 30
USER_ORDER_FIELDS = (
    "user_name", "display_name", "ip", "mac",
    "online_session_count", "last_seen_at", "online_systems",
)
NETWORK_ORDER_FIELDS = (
    "system_name", "user_name", "display_name", "ip", "mac",
    "device", "network_type", "login_at",
)


def _clamp_limit(raw, default=20):
    """limit<=0 表示「全部」；其余夹到上限，避免一次拉爆内存。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise BizError("limit 必须是整数")
    return 0 if value <= 0 else min(value, NETVIEW_MAX_ITEMS)


def _sort_key(value):
    """数字按数值排（补零成字符串），文本忽略大小写，混合类型也不会抛 TypeError。"""
    if isinstance(value, bool):
        return (0, str(value))
    if isinstance(value, (int, float)):
        return (0, f"{float(value):020.4f}")
    return (0, str(value).lower())


def _apply_ordering(items, ordering, allowed):
    """本地排序：空值统一沉底（升/降序都不占首屏），字段白名单防任意 key。"""
    if not ordering:
        return items
    field = ordering[1:] if ordering.startswith("-") else ordering
    if field not in allowed:
        raise BizError(f"不支持按 {field} 排序")
    filled, empty = [], []
    for item in items:
        (filled if item.get(field) not in (None, "") else empty).append(item)
    filled.sort(key=lambda item: _sort_key(item.get(field)), reverse=ordering.startswith("-"))
    return filled + empty


def _page_items(items, page, limit):
    total = len(items)
    if not limit:
        return {"total": total, "items": items}
    start = max(page - 1, 0) * limit
    return {"total": total, "items": items[start:start + limit]}


def _page_number(raw):
    try:
        return max(int(raw), 1)
    except (TypeError, ValueError):
        raise BizError("page 必须是整数")


def _cached(path, params, key):
    """读短缓存；未命中时按大 limit 拉全量再切片。

    下游 users/network 的列表接口不支持排序，统一在这里做——所以必须先拿全量。
    key 带版本号：采集完成后 bump 一次即可让所有旧缓存失效（无需按前缀扫描）。
    """
    key = f"netview:v{_list_version()}:{key}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    data = _netview_get(path, params)
    items = data.get("items") or [] if isinstance(data, dict) else []
    cache.set(key, items, NETVIEW_LIST_TTL)
    return items


LIST_VERSION_KEY = "netview:listver"


def _list_version():
    return cache.get(LIST_VERSION_KEY) or 0


def _bump_list_version():
    """新数据落地后让列表缓存立即失效，避免用户看到采集前的旧列表。"""
    if cache.add(LIST_VERSION_KEY, 1, None):
        return
    try:
        cache.incr(LIST_VERSION_KEY)
    except ValueError:
        cache.set(LIST_VERSION_KEY, 1, None)


class NetviewUsersView(NetviewBaseView):
    @extend_schema(summary="统一视图-所有用户列表", responses={200: dict})
    def get(self, request):
        q = request.query_params.get("q", "").strip()
        ordering = request.query_params.get("ordering", "").strip()
        page = _page_number(request.query_params.get("page", 1))
        limit = _clamp_limit(request.query_params.get("limit", 20))

        exact = request.query_params.get("exact")
        if exact:
            # 精准检索本身返回全量，不分页；排序交给前端/本地
            data = _netview_get("/api/users", {"exact": exact})
            items = _apply_ordering(data.get("items") or [], ordering, USER_ORDER_FIELDS)
            return ok({"total": len(items), "items": items})

        params = {"q": q, "limit": NETVIEW_MAX_ITEMS, "offset": 0}
        items = _cached("/api/users", params, f"netview:users:{q}")
        items = _apply_ordering(items, ordering, USER_ORDER_FIELDS)
        return ok(_page_items(items, page, limit))


class NetviewNetworkView(NetviewBaseView):
    @extend_schema(summary="统一视图-AC/无线/VPN 列表", responses={200: dict})
    def get(self, request):
        kind = request.query_params.get("kind", "wireless")
        if kind not in ("ac", "wireless", "vpn"):
            raise BizError("kind 只能是 ac / wireless / vpn")
        q = request.query_params.get("q", "").strip().lower()
        ordering = request.query_params.get("ordering", "").strip()
        page = _page_number(request.query_params.get("page", 1))
        limit = _clamp_limit(request.query_params.get("limit", 20))

        # 下游 network 接口不支持关键字检索，本地按可见字段过滤
        items = _cached(f"/api/network/{kind}", {"limit": NETVIEW_MAX_ITEMS, "offset": 0},
                        f"netview:net:{kind}")
        if q:
            items = [
                item for item in items
                if q in " ".join(str(item.get(field) or "") for field in
                                 ("user_name", "display_name", "ip", "mac", "device", "ap_name")).lower()
            ]
        items = _apply_ordering(items, ordering, NETWORK_ORDER_FIELDS)
        return ok(_page_items(items, page, limit))


class NetviewOverviewView(NetviewBaseView):
    permission_scope = "authenticated"

    @extend_schema(summary="统一视图-总览", responses={200: dict})
    def get(self, request):
        return ok(_netview_get("/api/overview"))


class NetviewTrendView(NetviewBaseView):
    permission_scope = "authenticated"

    @extend_schema(summary="统一视图-在线趋势", responses={200: dict})
    def get(self, request):
        hours = min(int(request.query_params.get("hours", 24)), 168)
        return ok(_netview_get("/api/overview/trend", {"hours": hours}))


class NetviewSystemsView(NetviewBaseView):
    @extend_schema(summary="统一视图-接入系统状态", responses={200: dict})
    def get(self, request):
        return ok(_netview_get("/api/systems"))


COLLECT_FLAG = "integration:netview:collecting"


def _collect_started_at():
    """读采集标记；超过最长执行时间视为残留（进程重启会丢掉后台线程）。"""
    raw = cache.get(COLLECT_FLAG)
    if raw is None:
        return None
    try:
        started = float(raw)
    except (TypeError, ValueError):
        cache.delete(COLLECT_FLAG)
        return None
    if time.time() - started > COLLECT_TIMEOUT:
        cache.delete(COLLECT_FLAG)
        return None
    return started


class NetviewCollectView(NetviewBaseView):
    """立即采集。

    原服务的 /api/collect/now 是同步执行（8 个系统并发，含 Selenium 采集器），
    一次可能跑几分钟。如果直接同步转发，HTTP 会先超时，用户只看到报错。
    所以这里改成「触发即返回」：后台线程跑采集，前端轮询状态，完成后自动刷新。
    """

    @extend_schema(summary="统一视图-立即采集", request=None, responses={200: dict})
    def post(self, request):
        if _collect_started_at() is not None:
            return ok({"running": True}, msg="采集已在进行中，请稍候")
        cache.set(COLLECT_FLAG, time.time(), COLLECT_FLAG_TTL)

        def _run():
            try:
                _netview_post("/api/collect/now", {}, timeout=COLLECT_TIMEOUT)
            except BizError as exc:
                logger.warning("立即采集失败：%s", exc)
            except Exception:  # noqa: BLE001
                logger.exception("立即采集异常")
            finally:
                cache.delete(COLLECT_FLAG)
                _bump_list_version()

        threading.Thread(target=_run, daemon=True, name="netview-collect").start()
        return ok({"running": True}, msg="已开始采集，完成后数据会自动刷新")

    @extend_schema(summary="统一视图-采集状态", responses={200: dict})
    def get(self, request):
        payload = {}
        try:
            payload = _netview_get("/api/collect/status")
        except Exception:  # noqa: BLE001
            # 采集高峰时原服务响应慢或正在忙，这里不报错，只回平台侧状态
            payload = {}
        if not isinstance(payload, dict):
            payload = {}

        started = _collect_started_at()
        if started is not None:
            # 原服务本轮采集时间已晚于触发时间 → 说明后台任务已经跑完（可能进程被重启），清掉标记
            try:
                last = datetime.fromisoformat(str(payload.get("last_collect_at")))
                if last.timestamp() >= started:
                    cache.delete(COLLECT_FLAG)
                    started = None
            except (TypeError, ValueError):
                logger.debug("忽略非关键异常", exc_info=True)
        payload["platform_running"] = started is not None
        return ok(payload)


# ---------------------------------------------------------------- 无线审计
def _wlan_dir():
    path = settings.WLAN_OUTPUT_DIR
    if not path or not os.path.isdir(path):
        raise BizError(f"无线审计输出目录不可用：{path}")
    return path


def _read_json(name, default):
    path = os.path.join(_wlan_dir(), name)
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, json.JSONDecodeError):
        return default


def _report_match(name):
    match = REPORT_RE.fullmatch(name) if isinstance(name, str) else None
    if not match:
        raise BizError("文件名非法")
    try:
        datetime.strptime("".join(match.groups()[:2]), "%Y%m%d%H%M%S")
    except ValueError:
        raise BizError("文件名日期非法")
    return match


@contextmanager
def _report_directory():
    """Pin both directories by descriptor; never follow a replaced reports link."""
    root_fd = directory_fd = None
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        root_fd = os.open(_wlan_dir(), flags)
        directory_fd = os.open("reports", flags, dir_fd=root_fd)
        yield directory_fd
    except OSError:
        raise BizError("报告目录不可读取")
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
        if root_fd is not None:
            os.close(root_fd)


def _report_path(name):
    """Compatibility for internal callers; content reads use _open_report."""
    _report_match(name)
    with _report_directory() as directory_fd:
        try:
            info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError:
            raise BizError("报告不存在或已被删除")
        if not stat.S_ISREG(info.st_mode):
            raise BizError("报告文件非法")
    return os.path.join(_wlan_dir(), "reports", name)


def _open_report(name):
    _report_match(name)
    with _report_directory() as directory_fd:
        fd = None
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=directory_fd)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise BizError("报告文件非法")
            stream = os.fdopen(fd, "rb")
            fd = None
            return stream
        except OSError:
            raise BizError("报告不可读取")
        finally:
            if fd is not None:
                os.close(fd)


def _report_files():
    result = []
    # A missing report directory is the normal pre-first-run state.
    if not os.path.lexists(os.path.join(_wlan_dir(), "reports")):
        return result
    with _report_directory() as directory_fd:
        for name in os.listdir(directory_fd):
            try:
                day, clock, ext = _report_match(name).groups()
                info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    continue
            except (OSError, BizError):
                continue
            result.append({
                "file": name,
                "date": f"{day[:4]}-{day[4:6]}-{day[6:]}",
                "time": f"{clock[:2]}:{clock[2:4]}:{clock[4:]}",
                "ext": ext,
                "size": info.st_size,
            })
    return sorted(result, key=lambda item: (item["date"], item["time"], item["file"]), reverse=True)


def _latest_csv():
    """返回 (文件名, 行列表)，取时间最新的那份 CSV 报告。"""
    csvs = [item for item in _report_files() if item["ext"] == "csv"]
    if not csvs:
        return "", []
    latest = csvs[0]
    from io import TextIOWrapper
    try:
        with _open_report(latest["file"]) as stream:
            with TextIOWrapper(stream, encoding="utf-8-sig", newline="") as fp:
                return latest["file"], list(csv.reader(fp))
    except (OSError, BizError):
        return latest["file"], []


def _parse_latest_risky():
    """与审计服务同口径：解析最新 CSV 的「非授权设备明细」段。"""
    report, rows = _latest_csv()
    if not rows:
        return {"report": report, "scan_time": "", "items": []}

    start = next((i for i, row in enumerate(rows) if row and row[0] == "## 非授权设备明细"), None)
    scan_time = next((row[1] for row in rows[:8] if len(row) > 1 and row[0] == "# 扫描时间"), "")
    items = []
    if start is not None and start + 1 < len(rows):
        header = rows[start + 1]
        col = {name: idx for idx, name in enumerate(header)}
        for row in rows[start + 2:]:
            if not row or row[0].startswith("#"):
                break

            def cell(name):
                index = col.get(name, -1)
                return row[index] if 0 <= index < len(row) else ""

            if cell("风险等级") not in ("critical", "high", "medium"):
                continue
            raw_name = cell("设备名")
            items.append({
                "ip": cell("IP"), "mac": cell("MAC"), "name": raw_name,
                "username": norm_user(raw_name),      # 去域前缀/邮箱后缀，供加白与展示
                "terminal": cell("终端类型"), "os": cell("识别OS"),
                "confidence": cell("置信度"), "chain": cell("判定证据链"),
                "evidence_summary": summarize_evidence(cell("识别OS"), cell("判定证据链")),
                "risk_level": cell("风险等级"), "risk_label": cell("风险标签"),
            })

    entries = _read_json("whitelist.json", [])
    whitelist = {norm_user(entry.get("value")) for entry in entries if entry.get("type") == "user"}
    mac_whitelist = {re.sub(r"[^0-9a-f]", "", str(entry.get("value", "")).lower())
                     for entry in entries if entry.get("type") == "mac"}
    mac_whitelist = {value for value in mac_whitelist if len(value) == 12}
    visible = [item for item in items if item["username"] not in whitelist
               and re.sub(r"[^0-9a-f]", "", item["mac"].lower()) not in mac_whitelist]
    return {
        "report": report,
        "scan_time": scan_time,
        "items": visible,
        "whitelisted_hidden": len(items) - len(visible),
    }


class WlanSummaryView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]
    permission_scope = "authenticated"

    @extend_schema(summary="无线审计-概览", responses={200: dict})
    def get(self, request):
        blacklist = _read_json("blacklist_cache.json", {"items": [], "synced_at": None})
        whitelist = _read_json("whitelist.json", [])
        blueprints = _read_json("blueprints.json", [])
        oplog = _read_json("oplog.json", [])
        reports = _report_files()
        risky = _parse_latest_risky()

        levels = {"critical": 0, "high": 0, "medium": 0}
        for item in risky.get("items", []):
            levels[item["risk_level"]] = levels.get(item["risk_level"], 0) + 1

        last_sync = blacklist.get("synced_at")
        try:
            run_state = _wlan_run_request("GET", "/api/run_status")
        except BizError:
            run_state = {"running": False, "phase": "unknown", "ok": None,
                         "freshness": "unknown", "error": "运行状态暂不可查询"}
        return ok({
            "blacklist_count": len(blacklist.get("items", [])),
            "blacklist_synced_at": datetime.fromtimestamp(last_sync).strftime("%Y-%m-%d %H:%M:%S")
            if last_sync else None,
            "whitelist_count": len(whitelist),
            "blueprint_count": len(blueprints),
            "oplog_count": len(oplog),
            "report_count": len(reports),
            "latest_report": reports[0] if reports else None,
            "historical_report_time": ((reports[0]["date"] + " " + reports[0]["time"])
                                       if reports else None),
            "run_state": run_state,
            **{key: run_state.get(key) for key in (
                "source_host", "source_reason", "source_mode", "source_time",
                "source_age_seconds", "freshness", "phase", "collect", "collect_ok")},
            "scan_time": risky.get("scan_time", ""),
            "risk_total": len(risky.get("items", [])),
            "risk_levels": levels,
            "whitelisted_hidden": risky.get("whitelisted_hidden", 0),
            "error": risky.get("error"),
        })


class WlanRiskyView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-风险设备", responses={200: dict})
    def get(self, request):
        return ok(_parse_latest_risky())


class WlanUserOptionsView(APIView):
    """加白时可选的用户名：统一视图在线用户 + 最新报告里出现的用户名 + 已有白名单用户。

    统一来源是「归一化后的用户名」（去域前缀 / 邮箱后缀），
    中文名只作为显示辅助，真正写进白名单的是归一化用户名。
    """

    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-用户名候选", responses={200: dict})
    def get(self, request):
        keyword = _clean(request.query_params.get("q"), 64).lower()
        bucket = {}

        def push(username, display=None, source=None, extra=None):
            name = norm_user(username)
            if not name:
                return
            item = bucket.setdefault(name, {"username": name, "display_name": "",
                                            "mac": "", "ip": "", "sources": []})
            if display and not item["display_name"]:
                item["display_name"] = str(display)
            for key, value in (extra or {}).items():
                if value and not item[key]:
                    item[key] = str(value)
            if source and source not in item["sources"]:
                item["sources"].append(source)

        # 1) 统一视图里的在线用户（带中文名，搜索体验最好）
        try:
            data = _netview_get("/api/users", {"q": keyword, "limit": 200})
            for row in data.get("items", []):
                push(row.get("user_name"), row.get("display_name"), "netview",
                     {"mac": row.get("mac"), "ip": row.get("ip")})
        except BizError:
            pass  # 统一视图不可达时，仍可用报告里的用户名

        # 2) 最新审计报告里出现过的用户名（含已离线的非授权设备）
        try:
            for item in _parse_latest_risky().get("items", []):
                push(item.get("name"), None, "report", {"mac": item.get("mac"), "ip": item.get("ip")})
        except BizError:
            logger.debug("忽略非关键异常", exc_info=True)

        # 3) 已在白名单里的用户名（便于复用/核对写法）
        for entry in _read_json("whitelist.json", []):
            if entry.get("type") == "user":
                push(entry.get("value"), None, "whitelist")

        items = list(bucket.values())
        if keyword:
            items = [item for item in items
                     if keyword in item["username"] or keyword in item["display_name"].lower()]
        items.sort(key=lambda item: item["username"])
        return ok({"items": items[:300], "total": len(items)})


class WlanBlacklistView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-黑名单", responses={200: dict})
    def get(self, request):
        data = _read_json("blacklist_cache.json", {"items": [], "synced_at": None})
        notes = _read_json("blacklist_notes.json", {})
        items = data.get("items", [])
        for item in items:
            item["note"] = notes.get(item.get("mac", ""), "")
        return ok({"items": items, "synced_at": data.get("synced_at"), "total": len(items)})


class WlanWhitelistView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-白名单", responses={200: dict})
    def get(self, request):
        items = _read_json("whitelist.json", [])
        for item in items:
            raw = str(item.get("value", ""))
            # 用户类型统一展示归一化后的用户名（去域前缀/邮箱后缀）
            item["value_display"] = norm_user(raw) if item.get("type") == "user" else raw
            if item.get("type") == "user" and item["value_display"] != raw.lower():
                item["value_raw"] = raw
        return ok({"items": items, "total": len(items)})


class WlanBlueprintsView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-接入点蓝图", responses={200: dict})
    def get(self, request):
        items = _read_json("blueprints.json", [])
        for item in items:
            uploaded = item.get("uploaded_at")
            item["uploaded_at_display"] = (
                datetime.fromtimestamp(uploaded).strftime("%Y-%m-%d %H:%M") if uploaded else ""
            )
        return ok({"items": items, "total": len(items)})


class WlanOplogView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-操作日志", responses={200: dict})
    def get(self, request):
        items = _read_json("oplog.json", [])
        try:
            limit = min(int(request.query_params.get("limit", 100)), 500)
        except (TypeError, ValueError):
            limit = 100
        return ok({"items": items[-limit:][::-1], "total": len(items)})


class WlanReportsView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-报告列表", responses={200: dict})
    def get(self, request):
        try:
            data = paginate_reports(_report_files(), request.query_params)
        except ValueError as exc:
            raise BizError(str(exc)) from None
        return ok(dict(data, base_url=settings.WLAN_BASE_URL.rstrip("/")))


# ---------------------------------------------------------------- 处置动作
# 审计服务的写操作需要它自己的会话 Cookie，这里在服务端登录一次并复用，
# 前端因此只需要面对本平台的一套鉴权（RBAC + 操作日志）。
_wlan_session = requests.Session()
_wlan_lock = threading.Lock()
MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$")


def _wlan_login(force=False):
    if not force and _wlan_session.cookies:
        return
    with _wlan_lock:
        if not force and _wlan_session.cookies:
            return
        base = settings.WLAN_BASE_URL.rstrip("/")
        try:
            resp = _wlan_session.post(f"{base}/api/login",
                                      json={"password": settings.WLAN_PASSWORD}, timeout=TIMEOUT)
        except requests.RequestException:
            raise BizError("审计服务不可达，请稍后重试")
        if resp.status_code != 200:
            # Authentication responses must not echo credential payloads into logs.
            raise BizError(f"审计服务登录失败：{resp.status_code}")


def _wlan_post(path, payload):
    """调用审计服务的写接口；会话过期自动重登一次。"""
    base = settings.WLAN_BASE_URL.rstrip("/")
    for attempt in (1, 2):
        _wlan_login(force=(attempt == 2))
        try:
            resp = _wlan_session.post(f"{base}{path}", json=payload, timeout=30)
        except requests.RequestException as exc:
            raise BizError(f"审计服务不可达：{exc}")
        if resp.status_code == 401 and attempt == 1:
            continue
        try:
            data = resp.json()
        except ValueError:
            data = {"msg": resp.text[:120]}
        if resp.status_code >= 400 or data.get("ok") is False:
            raise BizError(data.get("msg") or f"审计服务返回 {resp.status_code}")
        return data
    raise BizError("审计服务会话失效，请稍后重试")


def _clean(value, limit=100):
    text = "".join(ch for ch in str(value or "") if ch >= " ")
    return text.strip()[:limit]


class WlanBlockView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-拉黑设备", request=dict, responses={200: dict})
    def post(self, request):
        mac = _clean(request.data.get("mac")).replace("-", ":").upper()
        if not MAC_RE.match(mac):
            raise BizError("MAC 格式不正确，应为 aa:bb:cc:dd:ee:ff")
        payload = {
            "mac": mac,
            "name": _clean(request.data.get("name")),
            "dev_ip": _clean(request.data.get("ip")),
            "note": _clean(request.data.get("note")) or "平台手动拉黑",
            "manual": True,
        }
        data = _wlan_post("/api/block", payload)
        return ok({"mac": data.get("mac", mac)}, msg=data.get("msg") or f"已拉黑 {mac}")


class WlanUnblockView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-解除封禁", request=dict, responses={200: dict})
    def post(self, request):
        mac = _clean(request.data.get("mac")).replace("-", ":").upper()
        if not MAC_RE.match(mac):
            raise BizError("MAC 格式不正确")
        data = _wlan_post("/api/unblock", {"mac": mac})
        return ok({"mac": data.get("mac", mac)}, msg=data.get("msg") or f"已解除 {mac}")


class WlanWhitelistAddView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-加入白名单", request=dict, responses={200: dict})
    def post(self, request):
        kind = _clean(request.data.get("type"), 8).lower() or "mac"
        value = _clean(request.data.get("value"), 128)
        if kind not in ("user", "mac"):
            raise BizError("类型只能是 user 或 mac")
        if not value:
            raise BizError("请填写白名单对象")
        if kind == "mac":
            value = value.replace("-", ":").upper()
            if not MAC_RE.match(value):
                raise BizError("MAC 格式不正确")
        else:
            # 用户名统一存归一化结果，避免 域\xxx 与 xxx 被当成两个人
            value = norm_user(value)
            if not value:
                raise BizError("请填写用户名")
            if MAC_RE.match(value.replace("-", ":")):
                raise BizError("这看起来是 MAC 地址，请把类型切换为「MAC 地址」")
        data = _wlan_post("/api/whitelist_add", {
            "type": kind,
            "value": value,
            "note": _clean(request.data.get("note")) or "平台手动加白",
        })
        return ok({"type": kind, "value": value}, msg=data.get("msg") or "已加入白名单")


class WlanWhitelistDeleteView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-移出白名单", request=dict, responses={200: dict})
    def post(self, request):
        kind = _clean(request.data.get("type"), 8).lower()
        value = _clean(request.data.get("value"), 128)
        if kind not in ("user", "mac") or not value:
            raise BizError("缺少 type / value")
        value = norm_user(value) if kind == "user" else value.replace("-", ":").upper()
        data = _wlan_post("/api/whitelist_delete", {"type": kind, "value": value})
        return ok({"type": kind, "value": value}, msg=data.get("msg") or "已移出白名单")


# ---------------------------------------------------------------- 报告与审计触发
REPORT_TYPES = {
    "html": "text/html; charset=utf-8",
    "pdf": "application/pdf",
    "csv": "text/csv; charset=utf-8",
}


class WlanReportFileView(APIView):
    """报告在线预览 / 下载。

    不再暴露 8899 端口，报告由本服务直接从产出目录读取，
    文件名走白名单正则，杜绝目录穿越。
    """

    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-报告预览/下载", responses={200: None})
    def get(self, request):
        from urllib.parse import quote

        from django.http import FileResponse

        name = request.query_params.get("file", "")
        stream = _open_report(name)
        ext = name.rsplit(".", 1)[-1]
        download = request.query_params.get("download") == "1"
        response = FileResponse(stream, content_type=REPORT_TYPES.get(ext, "application/octet-stream"))
        disposition = "attachment" if download else "inline"
        response["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{quote(name)}"
        return response


class WlanReportDeleteView(APIView):
    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-删除报告", request=dict, responses={200: dict})
    def post(self, request):
        files = request.data.get("files") or []
        if isinstance(files, str):
            files = [files]
        if not isinstance(files, (list, tuple)) or not files:
            raise BizError("请提供要删除的报告文件名")
        if len(files) > 500:
            raise BizError("单次最多删除 500 个报告文件")
        for name in files:
            _report_match(name)
        files = list(dict.fromkeys(files))
        data = _wlan_post("/api/delete", {"files": files})
        deleted, missing, errors = data.get("deleted"), data.get("missing"), data.get("errors", [])
        if (not isinstance(deleted, list) or not isinstance(missing, list)
                or not isinstance(errors, list)):
            raise BizError("审计服务删除结果不完整，请刷新列表确认")
        failed = [item.get("file") for item in errors if isinstance(item, dict)]
        outcomes = deleted + missing + failed
        if (len(failed) != len(errors) or any(not isinstance(name, str) for name in outcomes)
                or len(outcomes) != len(set(outcomes)) or set(outcomes) != set(files)):
            raise BizError("审计服务删除结果不完整，请刷新列表确认")
        if errors:
            raise BizError(f"已删除 {len(deleted)} 个报告文件，{len(missing)} 个已不存在，"
                           f"{len(errors)} 个删除失败，请刷新列表后重试")
        message = f"已删除 {len(deleted)} 个报告文件"
        if missing:
            message += f"，{len(missing)} 个已不存在"
        return ok({"deleted": deleted, "missing": missing,
                   "deleted_count": len(deleted), "requested_count": len(files)}, msg=message)


WLAN_STATE_KEYS = (
    "schema_version", "running", "phase", "started_at", "finished_at", "ok",
    "collect_ok", "collect", "msg", "source_mode", "source_time", "source_age_seconds",
    "freshness", "report_freshness", "device_count", "zero_devices_verified", "collection_evidence",
    "report_time", "error_code", "error", "run_id", "trigger", "results",
    "last_success", "accepted", "data_available", "collector_available",
    "source_host", "source_reason", "reason", "capabilities", "schedule",
)


def _wlan_state(data):
    """Preserve explicit service evidence, never infer success from absent fields."""
    if not isinstance(data, dict):
        raise BizError("无线状态格式不正确")
    state = {key: data[key] for key in WLAN_STATE_KEYS if key in data}
    state.setdefault("running", False)
    state.setdefault("phase", "unknown")
    state.setdefault("ok", None)
    state.setdefault("collect_ok", None)
    state.setdefault("freshness", "unknown")
    if not isinstance(state["running"], bool):
        state.update(running=False, ok=False, phase="failed", error_code="invalid_status",
                     error="审计服务状态字段不完整")
    if state.get("ok") is True and not state["running"] and state.get("accepted") is not True:
        count = state.get("device_count")
        evidence = state.get("collection_evidence") or {}
        valid_count = (type(count) is int and count > 0) or (
            type(count) is int and count == 0 and state.get("zero_devices_verified") is True
            and isinstance(evidence, dict) and evidence.get("ok") is True)
        collect_required = state.get("collect") is True or state.get("source_mode") == "local_collect"
        if (state["phase"] != "complete" or (state.get("report_freshness") or state["freshness"]) != "fresh"
                or not state.get("source_time") or not state.get("report_time") or not valid_count
                or (collect_required and state.get("collect_ok") is not True)):
            state.update(ok=False, error_code="incomplete_evidence",
                         error="当前状态缺少新鲜输入、设备验证或报告产出证据")
    return state


def _wlan_run_request(method, path, payload=None):
    """Run/status only. Existing disposition actions are deliberately unchanged."""
    base = settings.WLAN_BASE_URL.rstrip("/")
    for attempt in (1, 2):
        _wlan_login(force=(attempt == 2))
        try:
            if method == "POST":
                resp = _wlan_session.post(f"{base}{path}", json=payload or {}, timeout=30)
            else:
                resp = _wlan_session.get(f"{base}{path}", timeout=TIMEOUT)
        except requests.RequestException:
            raise BizError("审计服务状态不可达，请稍后重试")
        if resp.status_code == 401 and attempt == 1:
            continue
        if resp.status_code in (401, 403):
            raise BizError("审计服务会话认证失败")
        try:
            data = resp.json()
        except ValueError:
            raise BizError("审计服务未返回有效状态")
        if not isinstance(data, dict):
            raise BizError(f"审计服务状态查询失败：{resp.status_code}")
        if resp.status_code >= 400 and "phase" not in data:
            # Run rejection is useful lifecycle evidence, even before a task has a phase.
            if (path == "/api/run" and data.get("accepted") is False
                    and isinstance(data.get("error_code"), str) and isinstance(data.get("msg"), str)):
                data = dict(data, phase="running" if data.get("running") is True else "rejected")
            else:
                raise BizError(f"审计服务状态查询失败：{resp.status_code}")
        state = _wlan_state(data)
        if resp.status_code >= 400:
            state["ok"] = False
        return state
    raise BizError("审计服务会话失效，请稍后重试")


class WlanRunView(APIView):
    """按服务端来源策略校验并审计；受理与最终完成分别返回。"""

    permission_classes = [IsAuthenticated, RBACPermission]

    @extend_schema(summary="无线审计-立即执行审计", request=dict, responses={200: dict})
    def post(self, request):
        payload = {}
        if "collect" in request.data:
            if not isinstance(request.data["collect"], bool):
                raise BizError("collect 必须为布尔值")
            payload["collect"] = request.data["collect"]
        data = _wlan_run_request("POST", "/api/run", payload)
        return ok(data, msg=data.get("msg") or "审计请求已受理，最终结果以运行状态为准")

    @extend_schema(summary="无线审计-审计运行状态", responses={200: dict})
    def get(self, request):
        return ok(_wlan_run_request("GET", "/api/run_status"))


urlpatterns = [
    path("integration/netview/overview/", NetviewOverviewView.as_view(), name="netview-overview"),
    path("integration/netview/trend/", NetviewTrendView.as_view(), name="netview-trend"),
    path("integration/netview/users/", NetviewUsersView.as_view(), name="netview-users"),
    path("integration/netview/network/", NetviewNetworkView.as_view(), name="netview-network"),
    path("integration/netview/systems/", NetviewSystemsView.as_view(), name="netview-systems"),
    path("integration/netview/collect/", NetviewCollectView.as_view(), name="netview-collect"),
    path("integration/netview/collect/status/", NetviewCollectView.as_view(),
         name="netview-collect-status"),
    path("integration/wlan/summary/", WlanSummaryView.as_view(), name="wlan-summary"),
    path("integration/wlan/risky/", WlanRiskyView.as_view(), name="wlan-risky"),
    path("integration/wlan/user_options/", WlanUserOptionsView.as_view(), name="wlan-user-options"),
    path("integration/wlan/blacklist/", WlanBlacklistView.as_view(), name="wlan-blacklist"),
    path("integration/wlan/whitelist/", WlanWhitelistView.as_view(), name="wlan-whitelist"),
    path("integration/wlan/blueprints/", WlanBlueprintsView.as_view(), name="wlan-blueprints"),
    path("integration/wlan/oplog/", WlanOplogView.as_view(), name="wlan-oplog"),
    path("integration/wlan/reports/", WlanReportsView.as_view(), name="wlan-reports"),
    path("integration/wlan/block/", WlanBlockView.as_view(), name="wlan-block"),
    path("integration/wlan/unblock/", WlanUnblockView.as_view(), name="wlan-unblock"),
    path("integration/wlan/whitelist/add/", WlanWhitelistAddView.as_view(), name="wlan-whitelist-add"),
    path("integration/wlan/whitelist/delete/", WlanWhitelistDeleteView.as_view(),
         name="wlan-whitelist-delete"),
    path("integration/wlan/report/", WlanReportFileView.as_view(), name="wlan-report-file"),
    path("integration/wlan/report/delete/", WlanReportDeleteView.as_view(),
         name="wlan-report-delete"),
    path("integration/wlan/run/", WlanRunView.as_view(), name="wlan-run"),
]
