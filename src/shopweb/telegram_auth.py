"""Проверка подписи Telegram Login Widget."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any


class TelegramAuthError(ValueError):
    pass


def verify_telegram_login(
    data: dict[str, Any],
    bot_token: str,
    *,
    max_age: int = 86400,
) -> dict[str, Any]:
    """Проверяет hash и auth_date, возвращает нормализованные данные."""
    token = (bot_token or "").strip()
    if not token:
        raise TelegramAuthError("Вход через Telegram не настроен")

    received_hash = str(data.get("hash") or "").strip()
    if not received_hash:
        raise TelegramAuthError("Telegram не передал подпись")

    check_pairs = []
    for key in sorted(data):
        if key == "hash":
            continue
        value = data[key]
        if value is None:
            continue
        check_pairs.append(f"{key}={value}")
    check_string = "\n".join(check_pairs)
    secret_key = hashlib.sha256(token.encode("utf-8")).digest()
    expected = hmac.new(
        secret_key, check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, received_hash.lower()):
        raise TelegramAuthError("Неверная подпись Telegram")

    try:
        auth_date = int(data.get("auth_date") or 0)
    except (TypeError, ValueError):
        raise TelegramAuthError("Некорректная дата авторизации")
    if auth_date <= 0 or abs(time.time() - auth_date) > max_age:
        raise TelegramAuthError("Срок авторизации Telegram истёк")

    try:
        telegram_id = int(data.get("id") or 0)
    except (TypeError, ValueError):
        telegram_id = 0
    if telegram_id <= 0:
        raise TelegramAuthError("Telegram не передал ID пользователя")

    return {
        "id": telegram_id,
        "first_name": str(data.get("first_name") or "")[:80],
        "last_name": str(data.get("last_name") or "")[:80],
        "username": str(data.get("username") or "").strip().lstrip("@")[:64],
        "photo_url": str(data.get("photo_url") or "")[:500],
        "auth_date": auth_date,
    }
