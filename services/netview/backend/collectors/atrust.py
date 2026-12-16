"""深信服 aTrust（零信任/VPN）采集器 —— 真实实现。

登录方式：aTrust 管理台是纯 SPA（/portal/index.html#/login），后端**没有**可
直接 POST 的登录接口，token 只存在于浏览器 localStorage。所以必须用 Selenium
开无头 Chrome 走一遍真实登录：填账号密码 → 勾协议 → 点登录 → 从 localStorage
抠 token + 收会话 cookie → 立刻关浏览器。请求带 `X-Csrf-Token` + 会话 cookie，
两者缺一即 401。

在线用户数据源：`GET /api/v1/monitor/getUserStatus?pageSize=500&pageIndex=1`，
返回全局在线用户列表（跨两台控制器）。每个元素 = 一条「账号 + 设备」会话，
其 vips[] 每个元素 = 一台在线设备（含 ip + proxyClientId 标注主/备网关节点）。

双控制器：aTrust 可主备部署（通过 targets 或 ATRUST_IPS 环境变量配置），getUserStatus 是全局
接口，登录任意一台即可拉到全部在线用户，所以这里只需登录**第一台**拉一次。

配置（System.extra）：
    targets:          [可选] 控制器列表（未配置时读取 ATRUST_IPS 环境变量）
      - name: aTrust-1
        base_url: https://atrust.example.com:4433
    atrust_user:      登录账号（默认读环境变量 ATRUST_USER，回退 UserSync）
    atrust_password:  登录密码（默认读环境变量 ATRUST_PASSWORD）
    driver_path:      chromedriver 路径（默认 /usr/bin/chromedriver）
    headless:         默认 true
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, List, Optional

from .base import BaseCollector, OnlineUser

import logging
logger = logging.getLogger(__name__)

# 默认控制器由 ATRUST_IPS（逗号分隔）提供，未配置时为空列表
_DEFAULT_TARGETS = []


def _env_targets():
    ips = [ip.strip() for ip in os.environ.get("ATRUST_IPS", "").split(",") if ip.strip()]
    return [{"name": f"aTrust-{i + 1}", "base_url": f"https://{ip}:4433"}
            for i, ip in enumerate(ips)]

# 登录页选择器（对应当前 aTrust 版本，换版本才需覆盖）
_SELECTORS = {
    "username": '//*[@id="username"]',
    "password": '//*[@id="password"]',
    "agree": '//*[@id="sangfor_main_auth_container"]/form/div/div/div[4]/div/label',
    "submit": '//*[@id="sangfor_main_auth_container"]/form/div/div/div[5]/button',
}


class ATrustCollector(BaseCollector):
    SYSTEM_TYPE = "atrust"

    def _cfg(self, key: str, default=None):
        return (self.extra or {}).get(key, default)

    def _targets(self) -> List[dict]:
        raw = self._cfg("targets")
        if isinstance(raw, list) and raw:
            out = []
            for t in raw:
                if isinstance(t, str):
                    t = {"base_url": t}
                out.append(dict(t))
            return out
        if isinstance(raw, dict):
            return [dict(raw)]
        return list(_DEFAULT_TARGETS) or _env_targets()

    def _credentials(self) -> tuple[str, str]:
        user = self._cfg("atrust_user") or self._cfg("username") or \
            os.environ.get("ATRUST_USER") or "UserSync"
        pwd = self._cfg("atrust_password") or self._cfg("password") or \
            os.environ.get("ATRUST_PASSWORD") or ""
        return str(user), str(pwd)

    # ------------------------------------------------------------------
    # Selenium 登录
    # ------------------------------------------------------------------
    def _ensure_no_proxy(self, *hosts: str):
        """把 localhost 与 aTrust 主机加进 NO_PROXY，避免 chromedriver/请求走代理。"""
        want = ["localhost", "127.0.0.1", "::1"]
        for raw in hosts:
            h = str(raw or "").replace("https://", "").replace("http://", "").split("/")[0]
            for part in (h, h.split(":")[0]):
                if part and part not in want:
                    want.append(part)
        for key in ("NO_PROXY", "no_proxy"):
            cur = os.environ.get(key) or ""
            parts = [p.strip() for p in cur.split(",") if p.strip()]
            os.environ[key] = ",".join(parts + [w for w in want if w not in parts])

    def _make_driver(self):
        try:
            from selenium import webdriver
            from selenium.webdriver.chrome.options import Options
            from selenium.webdriver.chrome.service import Service
        except ImportError as e:
            raise RuntimeError(
                "aTrust 采集需要 selenium 包。请在部署环境执行: "
                "pip install selenium") from e

        opts = Options()
        for a in ("--ignore-certificate-errors", "--no-sandbox",
                  "--disable-gpu", "--disable-dev-shm-usage"):
            opts.add_argument(a)
        if bool(self._cfg("headless", True)):
            opts.add_argument("--headless")
        # 复用固定 user-data-dir，避免每次生成随机临时目录长期堆积（曾塞满磁盘 12G）
        profile_dir = str(self._cfg("user_data_dir", "/tmp/atrust-chrome-profile") or "").strip()
        if profile_dir:
            os.makedirs(profile_dir, exist_ok=True)
            opts.add_argument(f"--user-data-dir={profile_dir}")

        # 容器内自带 chromium 时显式指定，避免 Selenium Manager 联网找浏览器失败
        if os.path.exists("/usr/bin/chromium") and not opts.binary_location:
            opts.binary_location = "/usr/bin/chromium"

        driver_path = str(self._cfg("driver_path", "/usr/bin/chromedriver") or "").strip()
        if driver_path and not os.path.exists(driver_path):
            raise RuntimeError(f"chromedriver 不存在: {driver_path}")
        try:
            service = Service(driver_path) if driver_path else Service()
        except TypeError:
            service = Service()
        try:
            return webdriver.Chrome(service=service, options=opts)
        except TypeError:
            return webdriver.Chrome(executable_path=driver_path or None, options=opts)

    def _login_one(self, base_url: str, username: str, password: str) -> tuple[str, dict]:
        """登录单台控制器，返回 (token, cookies)。"""
        from selenium.webdriver.common.by import By

        self._ensure_no_proxy(base_url)
        profile_dir = str(self._cfg("user_data_dir", "/tmp/atrust-chrome-profile") or "").strip()
        driver = self._make_driver()
        login_url = base_url.rstrip("/") + "/portal/index.html#/login"
        try:
            driver.get(login_url)
            time.sleep(2)  # 等前端渲染

            # 填账号密码。aTrust 是 Angular 前端，headless 下 send_keys 不会触发
            # 框架的 input 事件（页面仍提示 Please enter password），必须用 JS
            # 直接赋值并派发 input/change 事件。
            fill_js = ("var el=arguments[0], v=arguments[1]; el.focus(); el.value=v;"
                       "el.dispatchEvent(new Event('input',{bubbles:true}));"
                       "el.dispatchEvent(new Event('change',{bubbles:true}));")
            driver.execute_script(
                fill_js,
                driver.find_element(By.XPATH, _SELECTORS["username"]), username)
            driver.execute_script(
                fill_js,
                driver.find_element(By.XPATH, _SELECTORS["password"]), password)
            time.sleep(0.5)

            # 勾协议（有则点，无则跳过）
            try:
                agree = driver.find_element(By.XPATH, _SELECTORS["agree"])
                if not agree.is_selected():
                    agree.click()
            except Exception:
                logger.debug("忽略非关键异常", exc_info=True)

            # 点登录（用 JS 点，避免被浮层遮挡）
            submit = driver.find_element(By.XPATH, _SELECTORS["submit"])
            driver.execute_script("arguments[0].click();", submit)

            # 轮询 localStorage 抠 token
            token = ""
            deadline = time.time() + 12
            while time.time() < deadline:
                try:
                    token = driver.execute_script(
                        "return localStorage.getItem('token') || "
                        "sessionStorage.getItem('token') || '';") or ""
                except Exception:
                    token = ""
                if token:
                    break
                time.sleep(1)

            if not token:
                raise RuntimeError(
                    f"登录 {base_url} 后 12s 内未拿到 token，可能账号密码错误或被二次校验拦截")

            cookies = {}
            for c in (driver.get_cookies() or []):
                if c.get("name"):
                    cookies[str(c["name"])] = c.get("value")
            return str(token), cookies
        finally:
            try:
                driver.quit()
            except Exception:
                logger.debug("忽略非关键异常", exc_info=True)
            # 清理复用目录内的可删缓存（保留目录本身，下次继续复用，避免随机目录堆积）
            self._cleanup_profile(profile_dir)

    def _cleanup_profile(self, profile_dir: str):
        """退出后清掉复用 user-data-dir 里的临时缓存，防止膨胀。"""
        if not profile_dir or not os.path.isdir(profile_dir):
            return
        import shutil
        for name in os.listdir(profile_dir):
            p = os.path.join(profile_dir, name)
            try:
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.remove(p)
            except Exception:
                logger.debug("忽略非关键异常", exc_info=True)

    # ------------------------------------------------------------------
    # 拉取在线用户
    # ------------------------------------------------------------------
    def _call_get_user_status(self, base_url: str, token: str, cookies: dict) -> List[dict]:
        import requests
        import urllib3
        urllib3.disable_warnings()

        s = requests.Session()
        s.headers["X-Csrf-Token"] = token
        s.headers["Content-Type"] = "application/json"
        s.cookies.update(cookies)
        r = s.get(
            base_url.rstrip("/") + "/api/v1/monitor/getUserStatus",
            params={"pageSize": "500", "pageIndex": "1", "lang": "zh-CN"},
            timeout=self.timeout, verify=_VERIFY_OPT(),
        )
        r.raise_for_status()
        body = r.json()
        return ((body or {}).get("data") or {}).get("data") or []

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

    def fetch_online_users(self) -> List[OnlineUser]:
        username, password = self._credentials()
        if not password:
            raise RuntimeError(
                "aTrust 采集缺少登录密码。请在 System.extra.atrust_password 或环境变量 "
                "ATRUST_PASSWORD 填入")

        targets = self._targets()
        if not targets:
            raise RuntimeError("aTrust 未配置任何目标控制器")

        # getUserStatus 是全局接口，登录第一台拉一次即可拿到全部在线用户。
        # 若第一台登录失败，逐台尝试直到有一台成功。
        items: List[dict] = []
        last_err: Optional[Exception] = None
        for t in targets:
            base_url = str(t.get("base_url") or "").rstrip("/")
            if not base_url:
                continue
            try:
                token, cookies = self._login_one(base_url, username, password)
                items = self._call_get_user_status(base_url, token, cookies)
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
                continue
        if items is None or not items:
            if last_err:
                raise RuntimeError(f"aTrust 所有控制器登录/查询均失败: {last_err}")
            return []

        # 展开成「账号 + 设备」粒度：每条记录含 vips[]（多台设备）
        users: List[OnlineUser] = []
        for it in items:
            account = str(it.get("name") or "")
            display = str(it.get("displayName") or "")
            group_path = str(it.get("groupPath") or "")
            remote_ip = str(it.get("remoteIp") or "")
            vips = it.get("vips") or []
            if not isinstance(vips, list) or not vips:
                vips = [{}]
            for v in vips:
                if not isinstance(v, dict):
                    v = {}
                ip = v.get("ip") or it.get("ip") or ""
                node = v.get("proxyClientId") or ""
                # 主/备网关：nodeId 8E646D25=主(aTrust-21)，AD994423=备(aTrust-22)
                node_label = ""
                if node:
                    node_label = "主" if node.upper() == "8E646D25" else (
                        "备" if node.upper() == "AD994423" else node)
                users.append(OnlineUser(
                    session_id=str(it.get("id") or ""),
                    user_name=account,
                    display_name=display or None,
                    ip=ip or remote_ip or None,
                    mac=None,
                    device=display or account,
                    network_type="vpn",
                    login_at=self._parse_dt(it.get("lastLoginTime") or it.get("loginTime")),
                    duration_seconds=None,
                    traffic_in_bytes=None,
                    traffic_out_bytes=None,
                    raw={
                        "display_name": display,
                        "os": it.get("os") or v.get("os"),
                        "browser": it.get("browser") or v.get("browser"),
                        "node": node_label,
                        "node_id": node,
                        "account": account,
                        "group_path": group_path,
                        "virtual_ip": ip,
                        "remote_ip": remote_ip,
                        "remote_ip_location": it.get("remoteIpLocation"),
                        "user_directory_name": it.get("userDirectoryName"),
                    },
                ))
        return users


try:  # P2-9/P3-10：TLS 校验由 INSECURE_TLS 控制，默认保持历史行为
    from backend.tls_opts import verify_option as _VERIFY_OPT
except ImportError:  # wlanaudit / backend 侧无该模块时退化为不校验
    def _VERIFY_OPT():
        return False
