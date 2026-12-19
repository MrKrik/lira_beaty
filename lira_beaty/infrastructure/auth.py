"""Проверка подписи initData Telegram Mini App."""

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from .config import TOKEN


def verify_init_data(init: str):
    """Возвращает данные пользователя Telegram или None, если подпись неверна."""
    if not init:
        return None
    data = dict(parse_qsl(init, keep_blank_values=True))
    got = data.pop("hash", None)
    if not got:
        return None
    try:
        auth_date = int(data.get("auth_date", "0"))
    except (TypeError, ValueError):
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, got):
        return None
    now = time.time()
    if auth_date <= 0 or auth_date > now + 300 or now - auth_date > 86400:
        return None
    try:
        user = json.loads(data["user"])
        if not isinstance(user, dict) or not isinstance(user.get("id"), int):
            return None
        return user
    except (KeyError, json.JSONDecodeError, TypeError):
        return None
