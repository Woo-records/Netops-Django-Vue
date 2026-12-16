"""SVG 图形验证码。

替换 django-simple-captcha：不再建 captcha_captcha 表、不再需要定时清理过期行，
验证码直接存在缓存里，5 分钟自动过期，一次性使用。
"""
import random
import secrets
from io import StringIO

from django.core.cache import cache

CAPTCHA_TTL = 300
CAPTCHA_PREFIX = "captcha:"
CHARS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
FONT_SIZE = 30
WIDTH, HEIGHT = 120, 40


def _noise_paths(rng):
    paths = []
    for _ in range(4):
        x1, y1 = rng.randint(0, WIDTH), rng.randint(0, HEIGHT)
        x2, y2 = rng.randint(0, WIDTH), rng.randint(0, HEIGHT)
        paths.append(
            f'<path d="M{x1} {y1} Q{rng.randint(0, WIDTH)} {rng.randint(0, HEIGHT)} {x2} {y2}" '
            f'stroke="#c9d3e0" stroke-width="1" fill="none"/>'
        )
    return "".join(paths)


def generate_captcha():
    rng = random.Random()
    code = "".join(secrets.choice(CHARS) for _ in range(4))
    key = secrets.token_urlsafe(16)

    buffer = StringIO()
    buffer.write(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}"><rect width="100%" height="100%" fill="#f7f9fc"/>'
    )
    buffer.write(_noise_paths(rng))
    for index, char in enumerate(code):
        x = 12 + index * 26
        y = 28 + rng.randint(-3, 3)
        rotate = rng.randint(-14, 14)
        buffer.write(
            f'<text x="{x}" y="{y}" font-family="Verdana,Arial" font-size="{FONT_SIZE}" '
            f'font-weight="bold" fill="#2f4b7c" transform="rotate({rotate} {x} {y})">{char}</text>'
        )
    buffer.write("</svg>")

    cache.set(f"{CAPTCHA_PREFIX}{key}", code.upper(), CAPTCHA_TTL)
    return key, f"data:image/svg+xml;base64,{_b64(buffer.getvalue())}"


def _b64(text):
    import base64

    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def verify_captcha(key, code):
    if not key or not code:
        return False
    cache_key = f"{CAPTCHA_PREFIX}{key}"
    expected = cache.get(cache_key)
    cache.delete(cache_key)  # 一次性使用，无论对错都作废
    return bool(expected) and expected == str(code).strip().upper()
