"""深信服 AC（上网行为管理）采集器 —— Selenium 自动登录 + 会话内分页拉全量。

接口（已抓包确认）：
    POST https://<AC>:11443/cgi-bin/userlist.cgi
    Content-Type: application/json
    Body: {"opr":"query","limit":100,"start":0,"field":"logintime","direction":"DESC",
           "filter":{"filterobject":"all","terminal":"all",...}}
    返回：{"grid":{"data":[...],"count":N},"success":true}

鉴权（已抓包确认）：
    - Cookie: sangfor_session_id（主会话）
    - Header: x-sangfor-anticsrf（32 位 hex，与登录后 window.SFAntiCsrfToken 一致）
    登录页是 SPA（login.html），后端无直接 POST 登录接口，用 Selenium 无头登录，
    登录后抠 cookie + anticsrf，再 requests 直调分页拉全量。

分页（已实测确认）：标准 offset/limit，start 按固定步长 100 递增，无重复。

配置（通过 System.extra 传入，均可在系统配置表配置）：
    login_path:   登录页路径，默认 /login.html
    online_path:  在线用户接口，默认 /cgi-bin/userlist.cgi
    page_size:    每页条数，默认 100（AC web 支持一次 100）
    https_verify: 是否校验证书，默认 False（自签）
    cookie:       手动 Cookie 字符串（可选，绕过 Selenium；有 TTL，过期需重抓）
    anticsrf:     手动 anticsrf token（配合 cookie 使用）
    driver_path:  chromedriver 路径（留空让 selenium 自找）
    headless:     True（默认）
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

from .base import BaseCollector, OnlineUser, normalize_mac

import logging
logger = logging.getLogger(__name__)


class ACCollector(BaseCollector):
    SYSTEM_TYPE = "ac"

    DEFAULT_LOGIN_PATH = "/login.html"
    DEFAULT_ONLINE_PATH = "/cgi-bin/userlist.cgi"
    PAGE_SIZE = 100

    # ---- 登录页选择器（已按 login.html 实测结构确认）----
    SELECTORS = {
        "username": "user",
        "password": "password",
        "privacy": "enablePrivacy",
        "submit": "button",
    }

    def _detect_login_page(self, driver) -> str:
        """探测登录页版本：'new'=13.x UEDC SPA(login.php)，'old'=旧版(login.html)。

        新版特征：存在 input[name=user] 且无 id，容器 #uedc-ppkg-login_browser。
        老版特征：存在 getElementById('user')。
        """
        try:
            r = driver.execute_cdp_cmd("Runtime.evaluate", {
                "expression": """
                (function(){
                    var byName = document.querySelector('input[name=\"user\"]');
                    var byId = document.getElementById('user');
                    var container = document.getElementById('uedc-ppkg-login_browser');
                    if (byName && !byId && container) return 'new';
                    if (byId) return 'old';
                    if (byName) return 'new';
                    return 'unknown';
                })()
                """,
                "returnByValue": True,
            })
            return (r.get("result", {}).get("value") or "unknown")
        except Exception:
            return "unknown"

    def _cfg(self, key: str, default=None):
        return (self.extra or {}).get(key, default)

    def _ensure_no_proxy(self, host: str):
        """把 AC 内网地址加进 NO_PROXY，避免公司代理干扰。"""
        want = ["localhost", "127.0.0.1", "::1"]
        h = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", host).split("/")[0]
        for part in (h, h.split(":")[0]):
            if part and part not in want:
                want.append(part)
        for key in ("NO_PROXY", "no_proxy"):
            cur = os_environ_get(key)
            parts = [p.strip() for p in cur.split(",") if p.strip()]
            set_os_environ(key, ",".join(parts + [w for w in want if w not in parts]))

    def _login_selenium(self) -> Dict[str, str]:
        """Selenium 无头登录，返回 {sangfor_session_id, anticsrf, cookie_str}。

        登录用 CDP Runtime.evaluate 注入账号密码并点击（绕开 send_keys 在
        Chrome 无头下的可交互性卡死），登录后从 cookie 和 window.SFAntiCsrfToken
        抠出凭据，供 requests 直调使用。
        """
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service

        base = (self.base_url or "").rstrip("/")
        self._ensure_no_proxy(base)

        opts = Options()
        # 无 X server 环境下的无头参数。注意：--use-gl/--disable-egl 等在 Chromium 132+
        # 已废弃，保留反而可能导致 renderer 起不来，这里只留必要项。
        for a in ("--headless", "--no-sandbox", "--disable-dev-shm-usage",
                  "--disable-gpu", "--ignore-certificate-errors",
                  "--no-proxy-server"):
            opts.add_argument(a)

        # 复用固定 user-data-dir，避免每次生成随机临时目录长期堆积（曾塞满磁盘 12G）。
        # 按 system_id 区分目录：多台 AC 并发采集时各自独立，避免共享同一 profile 冲突
        default_dir = f"/tmp/ac-chrome-profile-{self.system_id}"
        profile_dir = str(self._cfg("user_data_dir", default_dir) or "").strip()
        if profile_dir:
            os.makedirs(profile_dir, exist_ok=True)
            opts.add_argument(f"--user-data-dir={profile_dir}")

        # 容器内自带 chromium/chromedriver 时显式指定，避免 Selenium Manager 联网找 driver 失败
        if os.path.exists("/usr/bin/chromium") and not opts.binary_location:
            opts.binary_location = "/usr/bin/chromium"

        kw = {}
        driver_path = self._cfg("driver_path", "")
        if not driver_path and os.path.exists("/usr/bin/chromedriver"):
            driver_path = "/usr/bin/chromedriver"
        if driver_path:
            kw["service"] = Service(driver_path)
        driver = webdriver.Chrome(options=opts, **kw)

        try:
            # 调大 chromedriver 读超时，避免内网页面慢导致读超时
            try:
                driver.command_executor._client_config.timeout = 180
                driver.set_page_load_timeout(30)
                driver.set_script_timeout(30)
            except Exception:
                logger.debug("忽略非关键异常", exc_info=True)

            login_path = self._cfg("login_path", self.DEFAULT_LOGIN_PATH)
            try:
                driver.get(base + login_path)
            except Exception:
                pass  # 页面加载超时但 DOM 可能已就绪，继续
            time.sleep(3)

            # 探测登录页版本：新版 13.x(login.php, UEDC SPA) / 老版(login.html)
            # 新版 /login.html 会被 JS 重定向到 /login.php，需多等一次渲染
            version = self._detect_login_page(driver)
            if version == "unknown" and not login_path.endswith("login.php"):
                # 可能被重定向了，再等一拍重新探测
                time.sleep(4)
                version = self._detect_login_page(driver)

            if version == "new":
                # ---- 新版 13.x：input[name=user/password/checkbox] + .uedc-ppkg-login_product-submit ----
                js = """
                (function(){
                    function setVal(sel, val){
                        var el = document.querySelector(sel);
                        if (!el) return 'no-el:' + sel;
                        var proto = Object.getPrototypeOf(el);
                        var desc = Object.getOwnPropertyDescriptor(proto, 'value');
                        if (desc && desc.set) { desc.set.call(el, val); } else { el.value = val; }
                        el.dispatchEvent(new Event('input', {bubbles:true}));
                        el.dispatchEvent(new Event('change', {bubbles:true}));
                        return 'ok:' + sel;
                    }
                    var out = [setVal('input[name="user"]', USER), setVal('input[name="password"]', PWD)];
                    var c = document.querySelector('input[name="checkbox"]');
                    if (c && !c.checked) { c.click(); out.push('privacy-clicked'); }
                    var b = document.querySelector('.uedc-ppkg-login_product-submit') ||
                            Array.from(document.querySelectorAll('button')).find(function(x){
                                return (x.innerText||'').indexOf('登录') >= 0; });
                    if (b) { b.click(); out.push('clicked'); } else { out.push('no-button'); }
                    return JSON.stringify(out);
                })()
                """
                js = js.replace("USER", json.dumps(self.username or "")) \
                       .replace("PWD", json.dumps(self.credential or ""))
                driver.execute_cdp_cmd("Runtime.evaluate", {
                    "expression": js, "returnByValue": True,
                })
            else:
                # ---- 老版 login.html：getElementById 注入 ----
                js = """
                (function(){
                    function setVal(id, val){
                        var el = document.getElementById(id);
                        if (!el) return 'no-el:' + id;
                        var proto = Object.getPrototypeOf(el);
                        var desc = Object.getOwnPropertyDescriptor(proto, 'value');
                        if (desc && desc.set) { desc.set.call(el, val); } else { el.value = val; }
                        el.dispatchEvent(new Event('input', {bubbles:true}));
                        el.dispatchEvent(new Event('change', {bubbles:true}));
                        return 'ok:' + id;
                    }
                    var out = [setVal('__USER__', USER), setVal('__PWD__', PWD)];
                    var c = document.getElementById('__PRIVACY__');
                    if (c && !c.checked) { c.click(); }
                    var b = document.getElementById('__SUBMIT__');
                    if (b) { b.click(); out.push('clicked'); } else { out.push('no-button'); }
                    return JSON.stringify(out);
                })()
                """
                js = (js.replace("__USER__", self.SELECTORS["username"])
                        .replace("__PWD__", self.SELECTORS["password"])
                        .replace("__PRIVACY__", self.SELECTORS["privacy"])
                        .replace("__SUBMIT__", self.SELECTORS["submit"])
                        .replace("USER", json.dumps(self.username or ""))
                        .replace("PWD", json.dumps(self.credential or "")))
                driver.execute_cdp_cmd("Runtime.evaluate", {
                    "expression": js, "returnByValue": True,
                })

            # 轮询 sangfor_session_id cookie 出现（新版登录流程长些，放宽到 25s）
            cookies = {}
            for _ in range(25):
                time.sleep(1)
                cookies = {c["name"]: c["value"] for c in driver.get_cookies()}
                if cookies.get("sangfor_session_id"):
                    break

            if not cookies.get("sangfor_session_id"):
                raise RuntimeError("登录失败：未拿到 sangfor_session_id，请检查账号密码/登录页结构")

            time.sleep(2)

            # 抠 anticsrf：window.SFAntiCsrfToken（32 位 hex）
            anticsrf = ""
            try:
                r = driver.execute_cdp_cmd("Runtime.evaluate", {
                    "expression": "window.SFAntiCsrfToken || ''", "returnByValue": True,
                })
                anticsrf = r.get("result", {}).get("value") or ""
            except Exception:
                anticsrf = ""

            cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
            return {"sangfor_session_id": cookies.get("sangfor_session_id", ""),
                    "anticsrf": anticsrf, "cookie_str": cookie_str}
        finally:
            try:
                driver.quit()
            except Exception:
                logger.debug("忽略非关键异常", exc_info=True)
            # 清理复用目录内的缓存，防止膨胀（保留目录本身，下次继续复用）
            try:
                if profile_dir and os.path.isdir(profile_dir):
                    for name in os.listdir(profile_dir):
                        p = os.path.join(profile_dir, name)
                        try:
                            if os.path.isdir(p):
                                import shutil
                                shutil.rmtree(p, ignore_errors=True)
                            else:
                                os.remove(p)
                        except Exception:
                            logger.debug("忽略非关键异常", exc_info=True)
            except Exception:
                logger.debug("忽略非关键异常", exc_info=True)

    def _build_body(self, start: int, limit: int) -> Dict[str, Any]:
        return {
            "opr": "query", "limit": limit, "start": start,
            "field": "logintime", "direction": "DESC",
            "filter": {
                "filterobject": "all", "terminal": "all",
                "ingress_installed": 0, "rulecheck_status": 10,
                "filtertype": {
                    "type": "user",
                    "group": {"groupvalue": "/", "enable": False},
                    "user": {"uservalue": "", "enable": True},
                    "ip": {"ipvalue": "", "enable": False},
                    "mac": {"macvalue": "", "enable": False},
                    "authCtl": {"ctl": {"all": "all"}, "enable": False},
                    "enable": False,
                },
            },
        }

    def _fetch_all(self) -> List[Dict[str, Any]]:
        """用 requests 直调 + offset 分页拉全量在线用户。"""
        import requests
        import urllib3
        urllib3.disable_warnings()

        base = (self.base_url or "").rstrip("/")
        self._ensure_no_proxy(base)
        url = f"{base}{self._cfg('online_path', self.DEFAULT_ONLINE_PATH)}"

        # 登录拿凭据（优先手动 Cookie，否则 Selenium 自动登录）
        cookie_str = self._cfg("cookie", "")
        anticsrf = self._cfg("anticsrf", "")
        if not cookie_str:
            creds = self._login_selenium()
            cookie_str = creds["cookie_str"]
            anticsrf = creds["anticsrf"]

        cookies = {}
        for part in cookie_str.split(";"):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                cookies[k.strip()] = v.strip()

        headers = {
            "Content-Type": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": base,
            "Referer": f"{base}/index.php",
        }
        if anticsrf:
            headers["x-sangfor-anticsrf"] = anticsrf

        page_size = int(self._cfg("page_size", self.PAGE_SIZE) or self.PAGE_SIZE)

        def _post(body):
            r = requests.post(url, json=body, headers=headers,
                              cookies=cookies, verify=bool(self._cfg("https_verify", False)),
                              timeout=self.timeout)
            return r.json()

        # 首页
        data = _post(self._build_body(0, page_size))
        grid = data.get("grid") or {}
        items = list(grid.get("data") or [])
        total = grid.get("count") or len(items)

        # 翻页（固定步长，去重兜底）
        if total > len(items):
            seen = {(str(it.get("ip") or ""), str(it.get("user_name") or "")) for it in items}
            start = page_size
            while start < total:
                pg = self._build_body(start, page_size)
                chunk = list((_post(pg).get("grid") or {}).get("data") or [])
                if not chunk:
                    break
                new = 0
                for it in chunk:
                    key = (str(it.get("ip") or ""), str(it.get("user_name") or ""))
                    if key in seen:
                        continue
                    seen.add(key)
                    items.append(it)
                    new += 1
                start += page_size
                if new == 0:
                    break  # 整页重复，已到尽头
        return items

    def fetch_online_users(self) -> List[OnlineUser]:
        items = self._fetch_all()
        users: List[OnlineUser] = []
        for it in items:
            raw_uname = str(it.get("user_name") or "")
            # 剥 AD 域前缀（DOMAIN\xxx -> xxx），统一账号格式
            uname = raw_uname.split("\\", 1)[1] if "\\" in raw_uname else raw_uname
            group = str(it.get("group") or "")
            # 分类必须用未剥前缀的原始账号：_classify_type 的「带域前缀 → 无线」
            # 规则依赖前缀存在，先剥再判会让这条规则永远不命中
            ntype = self._classify_type(group, raw_uname, it)
            # 中文名：优先 show_name（纯中文），回退从 name 里解析 "账号(中文名)"
            display_name = self._clean_placeholder(it.get("show_name")) or self._extract_cn_name(it.get("name"))
            users.append(OnlineUser(
                session_id=str(it.get("session_id") or it.get("id") or ""),
                user_name=uname,
                display_name=display_name,
                ip=it.get("ip") or it.get("user_ip") or it.get("src_ip"),
                mac=normalize_mac(self._clean_placeholder(it.get("mac") or it.get("user_mac"))),
                device=self._clean_placeholder(it.get("terminal") or it.get("device") or it.get("hostname")),
                network_type=ntype,
                login_at=self._parse_dt(it.get("logintime") or it.get("login_time")),
                duration_seconds=self._parse_duration(it.get("onlinetime") or it.get("duration")),
                traffic_in_bytes=self._to_int(it.get("in_bytes") or it.get("traffic_in")),
                traffic_out_bytes=self._to_int(it.get("out_bytes") or it.get("traffic_out")),
                raw={"group": group, "auth": it.get("auth"), **it},
            ))
        return users

    @staticmethod
    def _extract_cn_name(name):
        """从 'kitty.zhu(朱丽敏)' 这类 name 字段里提取括号内的中文名。"""
        if not name:
            return None
        s = str(name).strip()
        if "(" in s and ")" in s:
            inner = s.split("(", 1)[1].rsplit(")", 1)[0].strip()
            if inner:
                return inner
        return None

    @staticmethod
    def _clean_placeholder(v):
        """过滤 AC 返回的占位值，并还原 mojibake 编码。

        AC 部分字段有编码错乱（GBK 字节被当作 latin-1 解码），如：
          '移动终端' -> 'ç§»å\xa8¨ç»\x88ç«¯'、'未知类型' -> 'æ\x9cªç\x9f¥ç±»å\x9e\x8b'
        这里尝试 latin-1 反向编码还原，无法还原则保留原值。
        """
        if v is None:
            return None
        s = str(v).strip()
        if s in ("", "-", "N/A", "null", "None"):
            return None
        # mojibake 还原：latin-1 -> utf-8
        try:
            fixed = s.encode("latin-1").decode("utf-8")
            s = fixed
        except (UnicodeEncodeError, UnicodeDecodeError):
            logger.debug("忽略非关键异常", exc_info=True)
        # 过滤占位值（还原后可能是中文）
        if s in ("正在获取", "未知类型", "未知", "移动终端"):
            return None
        return s

    @staticmethod
    def _to_int(v):
        """安全转 int，兼容数字字符串；无法解析返回 None。"""
        if v is None or v == "":
            return None
        if isinstance(v, bool):
            return int(v)
        try:
            if isinstance(v, float):
                return int(v)
            return int(str(v).strip())
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _parse_duration(v):
        """解析在线时长。

        AC 的 onlinetime 是 'H:MM:SS' 字符串（如 '0:00:10' / '1:23:45'），
        也可能直接是秒数（int/str）。统一转为秒。
        """
        if v is None or v == "":
            return None
        if isinstance(v, (int, float)):
            return int(v)
        s = str(v).strip()
        # 纯数字字符串 → 秒
        if s.isdigit():
            return int(s)
        # 'H:MM:SS' 或 'MM:SS'
        parts = s.split(":")
        try:
            if len(parts) == 3:
                h, m, sec = int(parts[0]), int(parts[1]), int(parts[2])
                return h * 3600 + m * 60 + sec
            if len(parts) == 2:
                m, sec = int(parts[0]), int(parts[1])
                return m * 60 + sec
        except (ValueError, TypeError):
            logger.debug("忽略非关键异常", exc_info=True)
        return None

    @staticmethod
    def _classify_type(group: str, raw_uname: str, it: dict) -> str:
        """按 AC 的 group 字段区分有线/无线/访客。

        规则（结合现网 AC 分组命名）：
          - 含「无线GUEST」/「GUEST」/「guest」→ guest
          - 含「无线BYOD」/「BYOD」/「无线」→ wireless
          - 账号带域前缀（DOMAIN\\xxx）→ 无线（域认证走无线）
          - auth 含「不需要认证」→ guest
          - 其余 → wired（有线，AD 域认证）

        raw_uname 必须是**未剥域前缀**的原始账号，否则「带域前缀」这条
        永远判不出来（曾经就是先剥后判，导致该规则形同虚设）。
        """
        g = (group or "").upper()
        a = str(it.get("auth") or "")
        if "GUEST" in g:
            return "guest"
        if "BYOD" in g or "无线" in g:
            return "wireless"
        if "\\" in (raw_uname or ""):
            return "wireless"
        if "不需要认证" in a:
            return "guest"
        return "wired"

    @staticmethod
    def _parse_dt(v: Any):
        if not v:
            return None
        if isinstance(v, (int, float)):
            from datetime import datetime
            return datetime.fromtimestamp(v)
        try:
            from datetime import datetime
            return datetime.fromisoformat(str(v).replace("Z", ""))
        except Exception:
            return None


def os_environ_get(key: str) -> str:
    import os
    return os.environ.get(key) or ""


def set_os_environ(key: str, val: str):
    import os
    os.environ[key] = val
