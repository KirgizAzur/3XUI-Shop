"""HTTP-вебхуки платёжных систем (без CSRF)."""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

from .. import db, payments

bp = Blueprint("webhooks", __name__, url_prefix="/webhooks")
logger = logging.getLogger(__name__)


def _settings() -> dict:
    return db.get_settings()


def _raw_body() -> bytes:
    return request.get_data(cache=True) or b""


@bp.post("/yookassa")
def yookassa():
    payload = request.get_json(silent=True) or {}
    if payload.get("event") != "payment.succeeded":
        return "OK", 200
    try:
        result = payments.handle_yookassa(payload, _settings(), _raw_body())
    except Exception:
        logger.exception("Ошибка обработки вебхука ЮKassa")
        return "ERROR", 500
    if not result.get("ok"):
        logger.warning("ЮKassa вебхук отклонён: %s", result.get("error"))
        return "FORBIDDEN", 400
    return "OK", 200


@bp.post("/cryptobot")
def cryptobot():
    payload = request.get_json(silent=True) or {}
    try:
        result = payments.handle_cryptobot(
            payload, dict(request.headers), _raw_body(), _settings()
        )
    except Exception:
        logger.exception("Ошибка обработки вебхука CryptoBot")
        return "ERROR", 500
    if not result.get("ok"):
        logger.warning("CryptoBot вебхук отклонён: %s", result.get("error"))
        return "FORBIDDEN", 403 if "signature" in str(result.get("error")) else 400
    return "OK", 200


@bp.post("/heleket")
def heleket():
    payload = request.get_json(silent=True) or {}
    try:
        result = payments.handle_heleket(payload, _settings(), _raw_body())
    except Exception:
        logger.exception("Ошибка обработки вебхука Heleket")
        return "ERROR", 500
    if not result.get("ok"):
        logger.warning("Heleket вебхук отклонён: %s", result.get("error"))
        return "FORBIDDEN", 403
    return "OK", 200


@bp.post("/platega")
def platega():
    payload = request.get_json(silent=True) or {}
    try:
        result = payments.handle_platega(payload, dict(request.headers), _settings())
    except Exception:
        logger.exception("Ошибка обработки вебхука Platega")
        return "ERROR", 500
    if not result.get("ok"):
        logger.warning("Platega вебхук отклонён: %s", result.get("error"))
        return "FORBIDDEN", 403
    return "OK", 200


@bp.get("/health")
def health():
    return jsonify({"ok": True})
