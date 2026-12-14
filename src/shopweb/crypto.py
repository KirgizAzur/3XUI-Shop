"""Шифрование секретов (API-токены 3x-ui, пароли платёжных шлюзов).

Ключ выводится из SHOP_SECRET_KEY, поэтому в SQLite секреты лежат в виде
``enc:v1:...``. Если ключ изменить, сохранённые значения расшифровать нельзя —
их придётся ввести заново.
"""

from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from .config import SECRET_KEY

logger = logging.getLogger(__name__)

PREFIX = "enc:v1:"


def _fernet_for(secret_key: str) -> Fernet:
    digest = hashlib.sha256(secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


_FERNET = _fernet_for(SECRET_KEY)


def encrypt_with_key(value: str | None, secret_key: str) -> str | None:
    if not value or is_encrypted(value):
        return value
    token = _fernet_for(secret_key).encrypt(value.encode("utf-8")).decode("ascii")
    return PREFIX + token


def decrypt_with_key(value: str | None, secret_key: str) -> str | None:
    if not value or not is_encrypted(value):
        return value
    try:
        return _fernet_for(secret_key).decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise ValueError("Не удалось расшифровать секрет: неверный ключ бэкапа") from exc



def is_encrypted(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(value: str | None) -> str | None:
    if not value or is_encrypted(value):
        return value
    try:
        return PREFIX + _FERNET.encrypt(value.encode("utf-8")).decode("ascii")
    except Exception:  # pragma: no cover - неожиданная ошибка шифрования
        logger.exception("Не удалось зашифровать секрет")
        raise


def decrypt(value: str | None) -> str | None:
    if not value or not is_encrypted(value):
        return value
    try:
        return _FERNET.decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        logger.error("Не удалось расшифровать секрет: изменился SHOP_SECRET_KEY?")
        return value
    except Exception:  # pragma: no cover
        logger.exception("Ошибка расшифровки секрета")
        return value


def fingerprint(value: str | None) -> str:
    """Короткий отпечаток секрета для показа в интерфейсе."""
    if not value:
        return ""
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return f"{digest[:4]}…{digest[-4:]}"
