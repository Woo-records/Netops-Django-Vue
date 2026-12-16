"""TLS 校验开关（P2-9 / P3-10）。

内网设备（AC / aTrust）用的是自签证书，历史上代码写死 verify=False。
这里改为由环境变量 INSECURE_TLS 控制，默认 1 = 保持历史行为（不校验），
需要严格校验时设 INSECURE_TLS=0。
"""
import os

_TRUE = ("1", "true", "yes", "on")


def insecure_tls() -> bool:
    return str(os.getenv("INSECURE_TLS", "1")).strip().lower() in _TRUE


def verify_option():
    """requests 的 verify 参数：校验时返回 True，跳过校验时返回 False。"""
    return not insecure_tls()
