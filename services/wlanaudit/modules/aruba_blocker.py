# -*- coding: utf-8 -*-
"""
Aruba 控制器黑名单操作模块
==========================
通过 ArubaOS XML 接口 (execCommandReturnResult.xml) 执行 CLI 命令：
- 拉黑:   blmgr add-blacklist-client <MAC>
- 解除:   blmgr remove-blacklist-client <MAC>
- 查询:   show ap denylist-clients (旧版本回退 show ap blacklist-clients)

查询输出为 Aruba 私有表格格式，例：
<re><t tn="Client Denylist" nc="4"><th><h>STA</h><h>reason</h>...</th>
<r><c>mac</c><c>reason</c><c>block-time(sec)</c><c>remaining time(sec)</c></r>...</t></re>
统一解析为 [{列名: 值, ...}, ...]
"""

import html
import logging
import re
import urllib.parse

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger("aruba")

MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")


def normalize_mac(mac: str) -> str:
    """校验并规范 MAC 为 xx:xx:xx:xx:xx:xx 小写冒号格式，非法抛 ValueError"""
    mac = str(mac).strip()
    if not MAC_RE.match(mac):
        raise ValueError(f"非法MAC地址: {mac}")
    return mac.lower()


class ArubaBlocker:
    def __init__(self, cfg: dict):
        self.host = cfg["host"]
        self.username = cfg["username"]
        self.password = cfg["password"]
        self.timeout = int(cfg.get("timeout", 10))
        self.base = f"https://{self.host}:4343"
        self.session = requests.Session()
        self.session.verify=_VERIFY_OPT()
        self.uid = None

    # ---------- 登录/登出 ----------
    def login(self):
        res = self.session.post(f"{self.base}/v1/api/login",
                                data={"username": self.username, "password": self.password},
                                timeout=self.timeout)
        token = res.json().get("_global_result", {}).get("UIDARUBA") \
            or self.session.cookies.get("UIDARUBA")
        if not token:
            raise RuntimeError(f"Aruba登录失败: {res.text[:200]}")
        self.uid = token
        logger.info("Aruba登录成功: %s", self.host)

    def logout(self):
        if self.uid:
            try:
                self.session.get(f"{self.base}/v1/api/logout", params={"UIDARUBA": self.uid},
                                 timeout=self.timeout)
            except Exception:
                logger.debug("忽略非关键异常", exc_info=True)
            self.uid = None

    def __enter__(self):
        self.login()
        return self

    def __exit__(self, *a):
        self.logout()

    # ---------- CLI 执行 ----------
    def exec_cli(self, cmd: str) -> str:
        """执行CLI命令，返回原始输出文本；控制器返回<ERROR>时抛RuntimeError"""
        encoded = urllib.parse.quote(cmd)
        url = f"{self.base}/screens/cmnutil/execCommandReturnResult.xml?{encoded}"
        res = self.session.get(url, params={"UIDARUBA": self.uid}, timeout=self.timeout)
        text = res.text.strip()
        if res.status_code != 200:
            raise RuntimeError(f"命令执行HTTP {res.status_code}: {text[:200]}")
        if "<ERROR>" in text:
            raise RuntimeError(f"命令不被识别: {cmd} -> {text[:200]}")
        return text

    def add_blacklist(self, mac: str) -> str:
        mac = normalize_mac(mac)
        out = self.exec_cli(f"blmgr add-blacklist-client {mac}")
        logger.info("已下发拉黑: %s", mac)
        return out

    def remove_blacklist(self, mac: str) -> str:
        mac = normalize_mac(mac)
        out = self.exec_cli(f"blmgr remove-blacklist-client {mac}")
        logger.info("已下发解除拉黑: %s", mac)
        return out

    def get_blacklist(self) -> list:
        """查询黑名单，兼容 denylist/blacklist 两种命令命名；返回[{'mac':..,'reason':..,'block_time':..,'remaining':..}, ...]"""
        last_err = None
        for cmd in ("show ap denylist-clients", "show ap blacklist-clients"):
            try:
                raw = self.exec_cli(cmd)
                return self._parse_table(raw)
            except RuntimeError as e:
                last_err = e
        raise last_err

    # ---------- 表格解析 ----------
    @staticmethod
    def _parse_table(raw: str) -> list:
        """解析Aruba私有表格XML: <t tn="名称" nc="N"><th><h>列</h>...</th><r><c>值</c>...</r>...</t>
        返回[{列名: 值}]；时间列(block-time/remaining)转为int，解析失败保留原字符串"""
        tables = re.findall(r"<t\s+tn=\"([^\"]*)\"[^>]*>(.*?)</t>", raw, re.S)
        rows_out = []
        for _tn, tbody in tables:
            headers = [html.unescape(h).strip() for h in re.findall(r"<h>(.*?)</h>", tbody, re.S)]
            if not headers:
                continue
            for r in re.findall(r"<r>(.*?)</r>", tbody, re.S):
                cells = [html.unescape(c).strip() for c in re.findall(r"<c>(.*?)</c>", r, re.S)]
                if len(cells) != len(headers):
                    continue
                row = dict(zip(headers, cells))
                # 归一化为固定字段名，便于前端使用
                item = {
                    "mac": row.get("STA", row.get("Mac", "")),
                    "reason": row.get("reason", ""),
                    "block_time": row.get("block-time(sec)", ""),
                    "remaining": row.get("remaining time(sec)", ""),
                }
                for k in ("block_time", "remaining"):
                    try:
                        item[k] = int(item[k])
                    except (ValueError, TypeError):
                        logger.debug("忽略非关键异常", exc_info=True)
                rows_out.append(item)
        return rows_out


def human_seconds(sec) -> str:
    """秒数转人类可读：Permanent原样返回；数字转 X天X小时X分"""
    if not isinstance(sec, int):
        return str(sec)
    if sec <= 0:
        return "0"
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    parts = []
    if d:
        parts.append(f"{d}天")
    if h:
        parts.append(f"{h}小时")
    if m and not d:
        parts.append(f"{m}分")
    return "".join(parts) or f"{sec}秒"


try:  # P2-9/P3-10：TLS 校验由 INSECURE_TLS 控制，默认保持历史行为
    from backend.tls_opts import verify_option as _VERIFY_OPT
except ImportError:  # wlanaudit / backend 侧无该模块时退化为不校验
    def _VERIFY_OPT():
        return False
