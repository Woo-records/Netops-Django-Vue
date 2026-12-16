"""Shared operation-log boundary. Never change business storage/response values.

Only structured JSON/form bodies are logged. Redaction happens before serialization
and truncation. Unstructured lines mentioning a secret key are withheld in full:
trying to guess where an arbitrary password ends is not a safe logging policy.
"""
import json
import re
from collections.abc import Mapping

MASK = "***"
MAX_PARSE_BYTES = 1024 * 1024
_SECRET_PARTS = (
    "password", "passwd", "pwd", "secret", "token", "authorization",
    "community", "apikey", "privatekey", "credential", "captcha", "passphrase",
    "authkey", "privkey", "sshpass", "snmppass", "sessionid", "sessionkey",
    "密码", "口令", "密钥", "令牌", "团体字",
)
_LABEL = re.compile(r"[\w.-]+", re.UNICODE)


def sensitive_key(key):
    normalized = re.sub(r"[^\w]", "", str(key)).replace("_", "").casefold()
    return any(part in normalized for part in _SECRET_PARTS)


def _replace_values(text, secret_values=()):
    for value in sorted(set(secret_values), key=len, reverse=True):
        if value:
            text = text.replace(value, MASK)
    return text


def _plain_text(text, secret_values=()):
    # Replace known request secrets even if an error echoes them without a label.
    text = _replace_values(text, secret_values)
    return "\n".join(
        "[sensitive log line withheld]"
        if any(sensitive_key(label) for label in _LABEL.findall(line)) else line
        for line in text.split("\n")
    )


def _scalar_texts(value):
    # JSON spells booleans (and non-finite floats) differently from Python.
    # Keep matching textual: True must not match an unrelated numeric 1.
    return (str(value), json.dumps(value))


def mask(payload, secret_values=()):
    if isinstance(payload, Mapping):
        return {_replace_values(str(k), secret_values):
                MASK if sensitive_key(k) else mask(v, secret_values)
                for k, v in payload.items()}
    if isinstance(payload, list):
        return [mask(v, secret_values) for v in payload]
    if isinstance(payload, tuple):
        return tuple(mask(v, secret_values) for v in payload)
    if isinstance(payload, str):
        # JSON nested in message/detail fields is also a structured boundary.
        if payload.lstrip().startswith(("{", "[")):
            try:
                decoded = json.loads(payload)
            except (ValueError, RecursionError):
                return _plain_text(payload, secret_values)
            return json.dumps(mask(decoded, secret_values), ensure_ascii=False)
        return _plain_text(payload, secret_values)
    if payload is None:
        return payload
    if isinstance(payload, (bool, int, float)):
        return MASK if any(text in secret_values for text in _scalar_texts(payload)) else payload
    # Never call an arbitrary object's repr(), which may contain credentials.
    return "[unsupported log value]"


def payload_secrets(payload):
    """Find values before redacting siblings or serialized nested JSON echoes."""
    found = []

    def visit(value, sensitive=False, depth=0):
        if depth > 60:
            raise ValueError("log payload nesting limit")
        if isinstance(value, Mapping):
            for k, v in value.items():
                visit(v, sensitive or sensitive_key(k), depth + 1)
        elif isinstance(value, (list, tuple)):
            for v in value:
                visit(v, sensitive, depth + 1)
        elif isinstance(value, str):
            if sensitive and value:
                found.append(value)
            if value.lstrip().startswith(("{", "[")):
                try:
                    decoded = json.loads(value)
                except ValueError:
                    return
                visit(decoded, sensitive, depth + 1)
        elif sensitive and isinstance(value, (bool, int, float)):
            found.extend(_scalar_texts(value))

    visit(payload)
    return tuple(found)


def log_text(value, limit, secret_values=()):
    try:
        if secret_values is None:
            return "[log value withheld]"
        secrets = tuple(secret_values) + payload_secrets(value)
        redacted = mask(value, secrets)
        text = redacted if isinstance(redacted, str) else json.dumps(redacted, ensure_ascii=False)
        return text[:limit]
    except Exception:  # fail closed, including circular or excessive nesting
        return "[log value withheld]"


def request_payload(request):
    """Read already-parsed DRF data when available; never record raw/partial text."""
    try:
        data = getattr(request, "data", None)
        if isinstance(data, Mapping) and callable(getattr(data, "lists", None)):
            return {key: values for key, values in data.lists()}
        if isinstance(data, (Mapping, list, tuple)):
            return data
        length = str((getattr(request, "META", {}) or {}).get("CONTENT_LENGTH") or "")
        if length.isdigit() and int(length) > MAX_PARSE_BYTES:
            return None
        raw = request.body
        if not raw:
            return {}
        if len(raw) > MAX_PARSE_BYTES:
            return None
        text = raw.decode("utf-8", "strict")
        if text.lstrip().startswith(("{", "[")):
            data = json.loads(text)
            return data if isinstance(data, (dict, list)) else None
        content_type = str(getattr(request, "content_type", "") or "").split(";", 1)[0]
        if content_type in ("application/x-www-form-urlencoded", "multipart/form-data"):
            return {key: request.POST.getlist(key) for key in request.POST}
    except Exception:
        pass
    return None


def request_secrets(request):
    found = []

    def visit(value, sensitive=False, depth=0):
        if depth > 60:
            raise ValueError("log payload nesting limit")
        if isinstance(value, Mapping):
            for k, v in value.items():
                visit(v, sensitive or sensitive_key(k), depth + 1)
        elif isinstance(value, (list, tuple)):
            for v in value:
                visit(v, sensitive, depth + 1)
        elif sensitive and value is not None:
            found.extend(_scalar_texts(value) if isinstance(value, (bool, int, float)) else (str(value),))

    try:
        payload = request_payload(request)
        if payload is None:
            return None  # log_text fails closed when the secret set is unknowable
        found.extend(payload_secrets(payload))
        query = getattr(request, "query_params", None) or getattr(request, "GET", {})
        if callable(getattr(query, "lists", None)):
            query = {key: values for key, values in query.lists()}
        visit(query)
        visit(getattr(request, "COOKIES", {}) or {}, sensitive=True)
        for key, value in (getattr(request, "META", {}) or {}).items():
            if key.startswith("HTTP_") and sensitive_key(key) and value:
                found.append(str(value))
                # Errors may echo a bearer credential without its scheme.
                if key == "HTTP_AUTHORIZATION" and " " in str(value):
                    found.append(str(value).split(" ", 1)[1])
    except Exception:
        return None
    return tuple(found)


def request_body_text(request, limit):
    payload = request_payload(request)
    return "[unstructured body withheld]" if payload is None else log_text(payload, limit)
