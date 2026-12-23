"""Telegram Mini App: вход в личный кабинет по подписанным данным Telegram."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from flask import Blueprint, jsonify, render_template, request, url_for

from . import auth, db, telegram_bot

bp = Blueprint("telegram_app", __name__)


def _verify_init_data(init_data: str) -> dict | None:
    token = (db.get_setting("telegram_bot_token") or "").strip()
    if not token or not init_data:
        return None
    pairs = parse_qsl(init_data, keep_blank_values=True)
    values = dict(pairs)
    received_hash = values.pop("hash", "")
    if not received_hash:
        return None
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret_key = hmac.new(
        b"WebAppData", token.encode("utf-8"), hashlib.sha256
    ).digest()
    expected = hmac.new(
        secret_key, check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        return None
    try:
        auth_date = int(values.get("auth_date") or 0)
    except (TypeError, ValueError):
        return None
    if not auth_date or time.time() - auth_date > 86400:
        return None
    try:
        user = json.loads(values.get("user") or "{}")
    except json.JSONDecodeError:
        return None
    return user if isinstance(user, dict) and user.get("id") else None


@bp.get("/telegram-app")
def index():
    return render_template(
        "telegram_app.html",
        favicon_image=db.get_setting("favicon_image") or db.get_setting("logo_image"),
    )


@bp.post("/telegram-app/auth")
def app_auth():
    payload = request.get_json(silent=True) or {}
    init_data = str(payload.get("init_data") or "")
    tg_user = _verify_init_data(init_data)
    if not tg_user:
        return jsonify(ok=False, error="Не удалось проверить данные Telegram"), 401
    user = telegram_bot._site_user(tg_user)
    if not user:
        return jsonify(ok=False, error="Аккаунт не найден или регистрация закрыта"), 403
    if not user.get("email_verified", 1):
        return jsonify(
            ok=False,
            error="Подтвердите e-mail на сайте, затем войдите снова",
        ), 403
    auth.login_user(user, remember=True, device_hint="telegram_mini_app")
    return jsonify(ok=True, redirect=url_for("account.dashboard"))
