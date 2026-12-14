"""Отправка писем подтверждения e-mail (регистрация и смена почты)."""

from __future__ import annotations

import hashlib
import logging
import secrets

from flask import url_for

from . import config, db, email_service

logger = logging.getLogger(__name__)

TTL_MINUTES = 1440


def new_token() -> tuple[str, str]:
    """Возвращает (сырой токен, SHA-256 хэш для хранения в БД)."""
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode("utf-8")).hexdigest()


def _send_link(email: str, token: str, purpose: str = "register") -> bool:
    path = url_for("auth.verify_email_token", token=token)
    public = (config.PUBLIC_URL or "").rstrip("/")
    verify_url = (
        f"{public}{path}"
        if public
        else url_for("auth.verify_email_token", token=token, _external=True)
    )
    return email_service.send_email_verification(
        email, verify_url, purpose=purpose, ttl_minutes=TTL_MINUTES
    )


def send_verification(user_id: int, email: str, purpose: str = "register") -> bool:
    """Создаёт одноразовый токен и отправляет письмо со ссылкой подтверждения."""
    if purpose not in {"register", "change"}:
        return False
    if not email_service.smtp_configured():
        return False
    target = (email or "").strip().lower()
    if not target:
        return False
    token, token_hash = new_token()
    db.create_email_verification(
        int(user_id), target, purpose, token_hash, ttl_minutes=TTL_MINUTES
    )
    sent = _send_link(target, token, purpose)
    if not sent:
        db.delete_email_verifications(int(user_id), purpose)
        logger.warning(
            "Не удалось отправить письмо подтверждения e-mail (%s) пользователю #%s",
            purpose,
            user_id,
        )
    return sent


def send_pending_registration(email: str, token: str) -> bool:
    """Отправляет письмо для ещё не созданного аккаунта (pending_registrations)."""
    target = (email or "").strip().lower()
    if not target or not token or not email_service.smtp_configured():
        return False
    sent = _send_link(target, token, "register")
    if not sent:
        logger.warning(
            "Не удалось отправить письмо подтверждения для незавершённой регистрации %s",
            target,
        )
    return sent
