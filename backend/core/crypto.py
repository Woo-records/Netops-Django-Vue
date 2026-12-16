"""字段级加解密（P2-10）。

背景：SMTP / 告警邮箱 / 初始密码这些字段此前以明文落库，任何拿到 DB 读权限
或一份 dump 的人都能直接看到。这里用对称加密把它们变成不可读的密文。

设计取舍：
- 密钥来自 SECRET_KEY（已由 .env 注入）经 HKDF 派生出独立的 32 字节 Fernet key，
  不引入新配置项、不新增密钥分发负担；轮换 SECRET_KEY 即完成轮换。
- 密文带前缀 "enc:v1:"，读取时据此判断是否需要解密 —— 历史明文行原样可用，
  无需一次性迁移，也不会因为漏迁移而炸。
- 解密失败（密钥换过 / 数据被改）不抛异常而是返回空串并记日志，
  避免一条坏数据让整个配置页面 500。
"""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

logger = logging.getLogger("netops")

PREFIX = "enc:v1:"
_fernet_cache = None


def _fernet():
    global _fernet_cache
    if _fernet_cache is None:
        raw = str(getattr(settings, "SECRET_KEY", "") or "netops-fallback").encode("utf-8")
        # HKDF 简化版：HMAC-SHA256 派生固定 32 字节，再 base64 成 Fernet 要求的格式
        key = hashlib.pbkdf2_hmac("sha256", b"netops-field-encryption", raw, 60000, dklen=32)
        _fernet_cache = Fernet(base64.urlsafe_b64encode(key))
    return _fernet_cache


def encrypt(value):
    """明文 -> 密文；空值原样返回，已加密的不重复加密。"""
    if value is None or value == "":
        return value
    text = str(value)
    if text.startswith(PREFIX):
        return text
    return PREFIX + _fernet().encrypt(text.encode("utf-8")).decode("ascii")


def decrypt(value):
    """密文 -> 明文；非密文原样返回（兼容历史明文行）。"""
    if value is None or value == "":
        return value
    text = str(value)
    if not text.startswith(PREFIX):
        return text
    try:
        return _fernet().decrypt(text[len(PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError):
        logger.warning("字段解密失败：密钥可能已更换，请重新填写该配置")
        return ""


def is_encrypted(value):
    return isinstance(value, str) and value.startswith(PREFIX)


__all__ = ["encrypt", "decrypt", "is_encrypted", "PREFIX"]
