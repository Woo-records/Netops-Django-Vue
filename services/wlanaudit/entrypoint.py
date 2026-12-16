"""容器启动入口：把硬编码在 config.py 的连接信息改成环境变量，再启动原服务。

保持原 web_server.py 一行不改，避免影响它的审计逻辑（文件白名单、登录锁定等）。
"""
import os
import runpy
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402

config.DB_CONFIG.update({
    "host": os.getenv("DB_HOST", "mysql"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "netops"),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("WLAN_DB_NAME", "sys"),
})
config.DB_CONFIG["table"] = os.getenv("WLAN_DB_TABLE", config.DB_CONFIG.get("table", "aruba_global_users"))

# 容器内必须监听 0.0.0.0，配置里原本写的是服务器网卡 IP
config.WEB_CONFIG["host"] = os.getenv("WLAN_HOST", "0.0.0.0")
config.WEB_CONFIG["port"] = int(os.getenv("WLAN_PORT", "8899"))
if os.getenv("WLAN_PASSWORD"):
    config.WEB_CONFIG["password"] = os.getenv("WLAN_PASSWORD")

import runtime_config  # shared with supervised children; does not replace config.py

os.umask(0o077)
runpy.run_path("web_server.py", run_name="__main__")
