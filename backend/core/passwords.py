"""密码强度校验（统一入口，避免各处各写一套规则）。

规则（内部平台折中取舍）：
- 长度 ≥ 8；
- 至少两类字符（小写 / 大写 / 数字 / 符号）；
- 不能包含账号名；
- 拒绝几个最常见的弱口令。

不引入 django 的全套 AUTH_PASSWORD_VALIDATORS：内部账号由管理员统一创建，
过严的字典校验会让"重置密码"变成反复试错，收益不如前三条明显。
"""
import re

from core.exceptions import BizError

WEAK_PASSWORDS = {
    "password", "password1", "passw0rd", "12345678", "123456789", "1234567890",
    "admin@123", "admin1234", "qwerty123", "abc12345", "abcd1234", "1qaz2wsx",
    "p@ssw0rd", "iloveyou", "welcome1", "company123",
}
CLASS_PATTERNS = (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]")


def validate_password_strength(password, username=""):
    """不合法直接抛 BizError（平台统一业务异常）。"""
    password = password or ""
    if len(password) < 8:
        raise BizError("密码长度不能少于 8 位")
    if len(password) > 64:
        raise BizError("密码长度不能超过 64 位")
    if str(password).lower() in WEAK_PASSWORDS:
        raise BizError("该密码过于常见，请更换")
    classes = sum(1 for pattern in CLASS_PATTERNS if re.search(pattern, password))
    if classes < 2:
        raise BizError("密码需包含大小写字母、数字、符号中的至少两类")
    if username and len(username) >= 3 and username.lower() in password.lower():
        raise BizError("密码不能包含账号名")
    return password
