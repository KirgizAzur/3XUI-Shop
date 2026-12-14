"""Отправка писем подтверждения e-mail (регистрация и смена почты)."""

from __future__ import annotations

import hashlib
import logging
import secrets

from flask import url_for

from . import config, db, email_service

logger = logging.getLogger(__name__)

TTL_MINUTES = 1440


def send_verification(user_id: int, email: str, purpose: str = "register") -> bool:
    """Создаёт одноразовый токен и отправляет письмо со ссылкой подтверждения."""
    if purpose not in {"register", "change"}:
        return False
    if not email_service.smtp_configured():
        return False
    target = (email or "").strip().lower()
    if not target:
        return False
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    db.create_email_verification(
        int(user_id), target, purpose, token_hash, ttl_minutes=TTL_MINUTES
    )
    path = url_for("auth.verify_email_token", token=token)
    public = (config.PUBLIC_URL or "").rstrip("/")
    verify_url = (
        f"{public}{path}"
        if public
        else url_for("auth.verify_email_token", token=token, _external=True)
    )
    sent = email_service.send_email_verification(
        target, verify_url, purpose=purpose, ttl_minutes=TTL_MINUTES
    )
    if not sent:
        db.delete_email_verifications(int(user_id), purpose)
        logger.warning(
            "Не удалось отправить письмо подтверждения e-mail (%s) пользователю #%s",
            purpose,
            user_id,
        )
    return sent
