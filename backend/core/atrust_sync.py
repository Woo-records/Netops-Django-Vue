"""深信服 aTrust 目录同步适配器。

原项目 app_haiwai_mgt.sync_atrust_user 里硬编码了两台上网行为管理的 IP、
UserSync 账号与 user_directory_id，用 Selenium 登录 portal 拿 token，
再调 /api/v1/mirrorDirectory/syncNow 触发目录同步。

这里把逻辑参数化收敛到 settings（ATRUST_IPS / ATRUST_USER / ATRUST_PASSWORD /
ATRUST_USER_DIRECTORY_ID），并优先走「HTTP 登录」路径，Selenium 作为兜底：
- 若 ATRUST_LOGIN_MODE=http 或环境缺 Chrome，尝试直接 POST portal 登录拿 token；
- 否则回退 Selenium（需要容器内有 chrome + chromedriver）。
"""
import json
import logging
import time

import requests
from django.conf import settings

from core.exceptions import BizError
from core.tls import verify_option

logger = logging.getLogger("netops")


def _config():
    ips = getattr(settings, "ATRUST_IPS", []) or []
    if isinstance(ips, str):
        ips = [item.strip() for item in ips.split(",") if item.strip()]
    return {
        "ips": ips,
        "user": getattr(settings, "ATRUST_USER", "") or "UserSync",
        "password": getattr(settings, "ATRUST_PASSWORD", ""),
        "directory_id": getattr(settings, "ATRUST_USER_DIRECTORY_ID", ""),
        "mode": getattr(settings, "ATRUST_LOGIN_MODE", "auto"),
    }


def _sync_one(ip, cfg):
    """对单台 aTrust 触发目录同步，返回 (ok, 消息)。"""
    token, cookies = _login(ip, cfg)
    if not token:
        return False, "提取 token 失败"

    headers = {
        "Content-Type": "application/json",
        "X-Csrf-Token": token,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36",
    }
    payload = {}
    if cfg["directory_id"]:
        payload["userDirectoryId"] = cfg["directory_id"]
    try:
        resp = requests.post(
            f"https://{ip}:4433/api/v1/mirrorDirectory/syncNow",
            headers=headers, params={"lang": "zh-CN"}, json=payload,
            cookies=cookies, verify=verify_option(), timeout=20,
        )
        data = resp.json()
        if data.get("code") == 0 or data.get("success") is True:
            return True, "成功"
        return False, data.get("message") or data.get("msg") or f"HTTP {resp.status_code}"
    except requests.RequestException as exc:
        return False, str(exc)


def _login(ip, cfg):
    """登录 aTrust portal 拿 token + cookies。

    优先 HTTP 登录；失败且允许 Selenium 时回退浏览器。
    """
    token, cookies = _login_http(ip, cfg)
    if token:
        return token, cookies
    if cfg["mode"] in ("selenium", "auto"):
        return _login_selenium(ip, cfg)
    return None, {}


def _login_http(ip, cfg):
    """尝试用 JSON 接口登录（部分 aTrust 版本支持 /api/login）。"""
    try:
        resp = requests.post(
            f"https://{ip}:4433/api/login",
            json={"username": cfg["user"], "password": cfg["password"]},
            verify=verify_option(), timeout=15,
        )
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("token") or data.get("data", {}).get("token")
            if token:
                return token, dict(resp.cookies)
    except requests.RequestException as exc:
        # 不能静默：登录失败意味着目录同步整条链路没跑，调用方只看到"拿不到
        # token"，分不清是网络、证书还是口令问题。见 P3-7。
        logger.warning("aTrust HTTP 登录失败 %s: %s", ip, exc)
    return None, {}


def _make_driver(options):
    """创建 Chrome driver。

    配了 ATRUST_SELENIUM_URL（如 http://chrome:4444/wd/hub）时走
    Selenium Remote（独立 chrome 容器，推荐）；否则找本机 chromedriver。
    """
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    remote_url = getattr(settings, "ATRUST_SELENIUM_URL", "") or ""
    if remote_url:
        return webdriver.Remote(command_executor=remote_url, options=options)
    return webdriver.Chrome(service=Service("/usr/bin/chromedriver"), options=options)


def _login_selenium(ip, cfg):
    """Selenium 登录兜底（需要本机 chromedriver 或 ATRUST_SELENIUM_URL）。

    aTrust 是 Angular/Vue 前端，headless 下 send_keys 不触发框架 input 事件
    （页面仍提示 Please enter password），所以账号密码用 JS 直接赋值并派发
    input/change 事件；按钮可能被页脚遮挡，统一用 JS 点击——与 72 现网
    feishu_ops_agent 的成熟做法一致。
    """
    try:
        from selenium import webdriver
        from selenium.webdriver.common.by import By
    except ImportError:
        return None, {}

    options = webdriver.ChromeOptions()
    for arg in ("--ignore-certificate-errors", "--no-sandbox", "--disable-gpu",
                "--headless=new", "--disable-dev-shm-usage",
                "--window-size=1920,1080"):
        options.add_argument(arg)
    try:
        driver = _make_driver(options)
    except Exception as exc:  # noqa: BLE001
        logger.warning("aTrust Selenium 启动失败：%s", exc)
        return None, {}

    # JS 填值：赋 value 并派发 input/change，让前端框架感知
    fill_js = ("var el=arguments[0], v=arguments[1]; el.focus(); el.value=v;"
               "el.dispatchEvent(new Event('input',{bubbles:true}));"
               "el.dispatchEvent(new Event('change',{bubbles:true}));")
    try:
        driver.get(f"https://{ip}:4433/portal/index.html#/login")
        time.sleep(2)
        driver.execute_script(fill_js,
                              driver.find_element(By.XPATH, '//*[@id="username"]'), cfg["user"])
        time.sleep(0.5)
        driver.execute_script(fill_js,
                              driver.find_element(By.XPATH, '//*[@id="password"]'), cfg["password"])
        time.sleep(0.5)
        # 勾协议（有则勾，无则跳过）
        try:
            agree = driver.find_element(
                By.XPATH, '//*[@id="sangfor_main_auth_container"]/form/div/div/div[4]/div/label')
            if not agree.is_selected():
                driver.execute_script("arguments[0].click();", agree)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
        login_btn = driver.find_element(
            By.XPATH, '//*[@id="sangfor_main_auth_container"]/form/div/div/div[5]/button')
        driver.execute_script("arguments[0].click();", login_btn)

        token = None
        for _ in range(12):
            time.sleep(1)
            token = driver.execute_script('return localStorage.getItem("token") || sessionStorage.getItem("token");')
            if token:
                break
        cookies = {c["name"]: c["value"] for c in driver.get_cookies()}
        return token, cookies
    except Exception as exc:  # noqa: BLE001
        logger.warning("aTrust Selenium 登录异常：%s", exc)
        return None, {}
    finally:
        try:
            driver.quit()
        except Exception:  # noqa: BLE001
            pass


def sync_all():
    """对配置的所有 aTrust 触发目录同步，返回逐台结果。"""
    cfg = _config()
    if not cfg["ips"]:
        raise BizError("未配置 aTrust 节点（ATRUST_IPS）")
    if not cfg["password"]:
        raise BizError("未配置 aTrust 同步账号口令（ATRUST_PASSWORD）")

    results = []
    for ip in cfg["ips"]:
        ok_flag, msg = _sync_one(ip, cfg)
        results.append(f"{ip}: {'成功' if ok_flag else '失败(' + msg + ')'}")
    return results
