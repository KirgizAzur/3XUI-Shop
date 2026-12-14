"""Платёжные провайдеры и обработка оплат.

Поддерживаются:
* баланс пользователя (внутренний);
* ручной перевод с подтверждением администратором;
* ЮKassa (карты, СБП);
* CryptoBot (USDT);
* Heleket (криптовалюта);
* Platega (СБП / карты).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import requests

from . import db, provisioning

logger = logging.getLogger(__name__)

TIMEOUT = 25
_RATE_CACHE: dict[str, Any] = {"value": 0.0, "ts": 0.0}


class PaymentError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _post(url: str, *, json_body: Any = None, data: bytes | None = None, headers: dict | None = None, auth=None) -> requests.Response:
    try:
        return requests.post(
            url,
            json=json_body if data is None else None,
            data=data,
            headers=headers,
            auth=auth,
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise PaymentError(f"Платёжный сервис недоступен: {exc}") from exc


def _get(url: str, *, headers: dict | None = None, auth=None, params: dict | None = None) -> requests.Response:
    try:
        return requests.get(url, headers=headers, auth=auth, params=params, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise PaymentError(f"Платёжный сервис недоступен: {exc}") from exc


def _json(resp: requests.Response) -> dict:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------------------
# Доступные способы оплаты
# ---------------------------------------------------------------------------

def available_methods(settings: dict[str, str], user: dict | None = None) -> list[dict[str, str]]:
    methods: list[dict[str, str]] = []
    try:
        has_balance = float((user or {}).get("balance") or 0) > 0
    except (TypeError, ValueError):
        has_balance = False
    if settings.get("balance_enabled", "1") == "1" and user and has_balance:
        methods.append(
            {
                "id": "balance",
                "name": "Баланс",
                "description": "Мгновенно, без комиссии",
                "icon": "wallet",
                "badge": "Мгновенно",
            }
        )
    if settings.get("yookassa_enabled") == "1" and settings.get("yookassa_shop_id") and settings.get("yookassa_secret_key"):
        methods.append(
            {
                "id": "yookassa",
                "name": "Карта или СБП",
                "description": "ЮKassa: МИР, Visa, Mastercard, СБП",
                "icon": "card",
                "badge": "Популярно",
            }
        )
    if settings.get("cryptobot_enabled") == "1" and settings.get("cryptobot_token"):
        methods.append(
            {
                "id": "cryptobot",
                "name": "Криптовалюта",
                "description": "USDT через CryptoBot",
                "icon": "coin",
                "badge": "",
            }
        )
    if settings.get("heleket_enabled") == "1" and settings.get("heleket_merchant_id") and settings.get("heleket_api_key"):
        methods.append(
            {
                "id": "heleket",
                "name": "Криптовалюта",
                "description": "USDT, BTC, TON через Heleket",
                "icon": "coin",
                "badge": "",
            }
        )
    if settings.get("platega_enabled") == "1" and settings.get("platega_merchant_id") and settings.get("platega_api_key"):
        methods.append(
            {
                "id": "platega",
                "name": "СБП / карта",
                "description": "Platega — оплата по QR и картой",
                "icon": "qr",
                "badge": "",
            }
        )
    if settings.get("manual_enabled", "1") == "1":
        methods.append(
            {
                "id": "manual",
                "name": "Перевод вручную",
                "description": "По реквизитам, подтверждение администратором",
                "icon": "manual",
                "badge": "",
            }
        )
    return methods


def method_name(method: str) -> str:
    return {
        "balance": "Баланс",
        "yookassa": "ЮKassa",
        "cryptobot": "CryptoBot",
        "heleket": "Heleket",
        "platega": "Platega",
        "manual": "Ручной перевод",
    }.get(method, method)


# ---------------------------------------------------------------------------
# Создание платежа
# ---------------------------------------------------------------------------

def create_payment(order: dict, method: str, settings: dict[str, str], public_base: str) -> dict:
    if method == "manual":
        order_url = f"{public_base}/account/order/{order['public_id']}"
        db.update_order(
            int(order["id"]),
            status="awaiting_payment",
            payment_method="manual",
            payment_id=order.get("payment_id") or f"manual:{order['public_id']}",
            payment_url=order_url,
        )
        return {"payment_url": f"/account/order/{order['public_id']}", "manual": True}

    return_url = f"{public_base}/account/order/{order['public_id']}/return"
    if method == "yookassa":
        result = _create_yookassa(order, settings, return_url)
    elif method == "yookassa_embedded":
        result = _create_yookassa_embedded(order, settings, return_url)
    elif method == "yookassa_sbp":
        result = _create_yookassa_sbp(order, settings)
    elif method == "cryptobot":
        result = _create_cryptobot(order, settings, return_url)
    elif method == "heleket":
        result = _create_heleket(order, settings, return_url, public_base)
    elif method == "platega":
        result = _create_platega(order, settings, return_url)
    else:
        raise PaymentError("Неизвестный способ оплаты")

    db.update_order(
        int(order["id"]),
        payment_method=method,
        payment_id=result["payment_id"],
        payment_url=result["payment_url"],
        payment_qr=result.get("qr_data") or "",
        payment_token=result.get("confirmation_token") or "",
        status="created",
    )
    return result


def _create_yookassa(order: dict, settings: dict[str, str], return_url: str) -> dict:
    shop_id = settings.get("yookassa_shop_id", "").strip()
    secret = settings.get("yookassa_secret_key", "").strip()
    if not shop_id or not secret:
        raise PaymentError("ЮKassa не настроена")
    body: dict[str, Any] = {
        "amount": {"value": f"{float(order['total']):.2f}", "currency": "RUB"},
        "capture": True,
        "confirmation": {"type": "redirect", "return_url": return_url},
        "description": f"Заказ {order['public_id']} — VPN-подписка",
        "metadata": {"order_public_id": order["public_id"]},
    }
    if settings.get("yookassa_receipts") == "1" and order.get("email"):
        body["receipt"] = {
            "customer": {"email": order["email"]},
            "items": [
                {
                    "description": "VPN-подписка",
                    "quantity": "1.00",
                    "amount": {"value": f"{float(order['total']):.2f}", "currency": "RUB"},
                    "vat_code": 1,
                    "payment_subject": "service",
                    "payment_mode": "full_payment",
                }
            ],
        }
    resp = _post(
        "https://api.yookassa.ru/v3/payments",
        json_body=body,
        headers={"Idempotence-Key": order["public_id"]},
        auth=(shop_id, secret),
    )
    data = _json(resp)
    if resp.status_code not in (200, 201):
        message = data.get("description") or data.get("type") or resp.text[:200]
        raise PaymentError(f"ЮKassa: {message}")
    confirmation = data.get("confirmation") or {}
    pay_url = confirmation.get("confirmation_url")
    if not pay_url:
        raise PaymentError("ЮKassa не вернула ссылку на оплату")
    return {"payment_id": str(data.get("id")), "payment_url": pay_url}


def _create_yookassa_embedded(order: dict, settings: dict[str, str], return_url: str) -> dict:
    shop_id = settings.get("yookassa_shop_id", "").strip()
    secret = settings.get("yookassa_secret_key", "").strip()
    if not shop_id or not secret:
        raise PaymentError("ЮKassa не настроена")
    body: dict[str, Any] = {
        "amount": {"value": f"{float(order['total']):.2f}", "currency": "RUB"},
        "capture": True,
        "confirmation": {"type": "embedded", "return_url": return_url},
        "description": f"Заказ {order['public_id']} — VPN-подписка",
        "metadata": {"order_public_id": order["public_id"]},
    }
    if settings.get("yookassa_receipts") == "1" and order.get("email"):
        body["receipt"] = {
            "customer": {"email": order["email"]},
            "items": [
                {
                    "description": "VPN-подписка",
                    "quantity": "1.00",
                    "amount": {"value": f"{float(order['total']):.2f}", "currency": "RUB"},
                    "vat_code": 1,
                    "payment_subject": "service",
                    "payment_mode": "full_payment",
                }
            ],
        }
    resp = _post(
        "https://api.yookassa.ru/v3/payments",
        json_body=body,
        headers={"Idempotence-Key": order["public_id"] + "-embedded"},
        auth=(shop_id, secret),
    )
    data = _json(resp)
    if resp.status_code not in (200, 201):
        message = data.get("description") or data.get("type") or resp.text[:200]
        raise PaymentError(f"ЮKassa: {message}")
    confirmation = data.get("confirmation") or {}
    token = confirmation.get("confirmation_token")
    if not token:
        raise PaymentError("ЮKassa не вернула токен формы оплаты")
    return {
        "payment_id": str(data.get("id")),
        "payment_url": f"/account/order/{order['public_id']}",
        "confirmation_token": str(token),
    }


def _create_yookassa_sbp(order: dict, settings: dict[str, str]) -> dict:
    shop_id = settings.get("yookassa_shop_id", "").strip()
    secret = settings.get("yookassa_secret_key", "").strip()
    if not shop_id or not secret:
        raise PaymentError("ЮKassa не настроена")
    body: dict[str, Any] = {
        "amount": {"value": f"{float(order['total']):.2f}", "currency": "RUB"},
        "capture": True,
        "payment_method_data": {"type": "sbp"},
        "confirmation": {"type": "qr"},
        "description": f"Заказ {order['public_id']} — VPN-подписка",
        "metadata": {"order_public_id": order["public_id"]},
    }
    if settings.get("yookassa_receipts") == "1" and order.get("email"):
        body["receipt"] = {
            "customer": {"email": order["email"]},
            "items": [
                {
                    "description": "VPN-подписка",
                    "quantity": "1.00",
                    "amount": {"value": f"{float(order['total']):.2f}", "currency": "RUB"},
                    "vat_code": 1,
                    "payment_subject": "service",
                    "payment_mode": "full_payment",
                }
            ],
        }
    resp = _post(
        "https://api.yookassa.ru/v3/payments",
        json_body=body,
        headers={"Idempotence-Key": order["public_id"] + "-sbp"},
        auth=(shop_id, secret),
    )
    data = _json(resp)
    if resp.status_code not in (200, 201):
        message = data.get("description") or data.get("type") or resp.text[:200]
        raise PaymentError(f"ЮKassa СБП: {message}")
    confirmation = data.get("confirmation") or {}
    qr_data = confirmation.get("confirmation_data")
    if not qr_data:
        raise PaymentError("ЮKassa не вернула QR-код для оплаты")
    return {
        "payment_id": str(data.get("id")),
        "payment_url": f"/account/order/{order['public_id']}",
        "qr_data": str(qr_data),
    }


def get_usdt_rub_rate(settings: dict[str, str] | None = None) -> float:
    now = time.time()
    if _RATE_CACHE["value"] and now - _RATE_CACHE["ts"] < 600:
        return float(_RATE_CACHE["value"])
    try:
        resp = _get("https://api.coingecko.com/api/v3/simple/price?ids=tether&vs_currencies=rub")
        data = _json(resp)
        value = float((data.get("tether") or {}).get("rub") or 0)
        if value > 0:
            _RATE_CACHE.update({"value": value, "ts": now})
            return value
    except Exception:
        logger.warning("Не удалось получить курс USDT/RUB", exc_info=True)
    if settings:
        try:
            value = float(settings.get("usdt_rub_rate") or 0)
            if value > 0:
                _RATE_CACHE.update({"value": value, "ts": now})
                return value
        except ValueError:
            pass
    return 90.0


def _create_cryptobot(order: dict, settings: dict[str, str], return_url: str) -> dict:
    token = settings.get("cryptobot_token", "").strip()
    if not token:
        raise PaymentError("CryptoBot не настроен")
    rate = get_usdt_rub_rate(settings)
    amount_usdt = round(float(order["total"]) / rate, 2)
    if amount_usdt < 0.01:
        raise PaymentError("Сумма слишком мала для оплаты в USDT")
    body = {
        "asset": "USDT",
        "amount": f"{amount_usdt:.2f}",
        "description": f"VPN-подписка, заказ {order['public_id']}",
        "payload": order["public_id"],
        "paid_btn_name": "callback",
        "paid_btn_url": return_url,
        "allow_comments": False,
        "allow_anonymous": False,
    }
    resp = _post(
        "https://pay.crypt.bot/api/createInvoice",
        json_body=body,
        headers={"Crypto-Pay-API-Token": token},
    )
    data = _json(resp)
    result = data.get("result") or {}
    if not data.get("ok") or not result.get("invoice_id"):
        raise PaymentError(f"CryptoBot: {data.get('error') or resp.text[:160]}")
    pay_url = result.get("bot_invoice_url") or result.get("mini_app_invoice_url") or result.get("web_app_invoice_url")
    if not pay_url:
        raise PaymentError("CryptoBot не вернул ссылку на оплату")
    return {"payment_id": str(result["invoice_id"]), "payment_url": pay_url}


def _heleket_sign(body_bytes: bytes, api_key: str) -> str:
    return hashlib.md5(base64.b64encode(body_bytes) + api_key.encode("utf-8")).hexdigest()


def _create_heleket(order: dict, settings: dict[str, str], return_url: str, public_base: str) -> dict:
    merchant = settings.get("heleket_merchant_id", "").strip()
    api_key = settings.get("heleket_api_key", "").strip()
    if not merchant or not api_key:
        raise PaymentError("Heleket не настроен")
    payment_id = f"hl_{order['public_id']}"
    body = {
        "amount": f"{float(order['total']):.2f}",
        "currency": "RUB",
        "order_id": payment_id,
        "url_callback": f"{public_base}/webhooks/heleket",
        "url_success": return_url,
        "url_return": return_url,
        "lifetime": 3600,
    }
    body_bytes = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    resp = _post(
        "https://api.heleket.com/v1/payment",
        data=body_bytes,
        headers={
            "Content-Type": "application/json",
            "merchant": merchant,
            "sign": _heleket_sign(body_bytes, api_key),
        },
    )
    data = _json(resp)
    if resp.status_code not in (200, 201):
        raise PaymentError(f"Heleket: {data.get('message') or resp.text[:160]}")
    state = data.get("state") if isinstance(data.get("state"), dict) else data
    nested = state.get("result") if isinstance(state.get("result"), dict) else {}
    pay_url = (
        state.get("url")
        or state.get("payment_url")
        or state.get("pay_url")
        or nested.get("url")
        or nested.get("payment_url")
        or data.get("url")
    )
    if not pay_url:
        raise PaymentError("Heleket не вернул ссылку на оплату")
    return {"payment_id": payment_id, "payment_url": pay_url}


def _create_platega(order: dict, settings: dict[str, str], return_url: str) -> dict:
    merchant = settings.get("platega_merchant_id", "").strip()
    api_key = settings.get("platega_api_key", "").strip()
    if not merchant or not api_key:
        raise PaymentError("Platega не настроена")
    transaction_id = str(uuid.uuid4())
    body = {
        "paymentMethod": 2,
        "id": transaction_id,
        "paymentDetails": {"amount": float(order["total"]), "currency": "RUB"},
        "description": f"VPN-подписка, заказ {order['public_id']}",
        "return": return_url,
        "failedUrl": return_url,
        "payload": order["public_id"],
    }
    resp = _post(
        "https://app.platega.io/transaction/process",
        json_body=body,
        headers={"X-MerchantId": merchant, "X-Secret": api_key},
    )
    data = _json(resp)
    if resp.status_code not in (200, 201):
        raise PaymentError(f"Platega: {data.get('message') or resp.text[:160]}")
    pay_url = data.get("redirect") or data.get("url")
    if not pay_url:
        raise PaymentError("Platega не вернула ссылку на оплату")
    return {
        "payment_id": transaction_id,
        "payment_url": pay_url,
    }


# ---------------------------------------------------------------------------
# Проверка статуса (для страницы возврата)
# ---------------------------------------------------------------------------

def refresh_order(order: dict, settings: dict[str, str]) -> dict:
    if not order or order.get("status") == "completed":
        return {"ok": True, "status": order.get("status") if order else ""}
    method = order.get("payment_method") or ""
    paid = False
    try:
        if method in {"yookassa", "yookassa_sbp", "yookassa_embedded"} and order.get("payment_id"):
            paid = _check_yookassa(order["payment_id"], settings)
        elif method == "cryptobot" and order.get("payment_id"):
            paid = _check_cryptobot(str(order["payment_id"]), settings)
    except PaymentError:
        logger.warning("Не удалось проверить платёж %s", order.get("payment_id"), exc_info=True)
        return {"ok": False, "error": "Платёжный сервис временно недоступен"}

    if paid:
        db.mark_order_paid(int(order["id"]), payment_id=order.get("payment_id"), method=method)
        result = provisioning.fulfill_order(int(order["id"]), method=method)
        return {"ok": True, "status": "completed" if result.get("ok") else "failed", "error": result.get("error", "")}
    return {"ok": True, "status": db.get_order(int(order["id"]))["status"]}


def _check_yookassa(payment_id: str, settings: dict[str, str]) -> bool:
    data = _fetch_yookassa(payment_id, settings)
    return bool(data and data.get("status") == "succeeded")


def _fetch_yookassa(payment_id: str, settings: dict[str, str]) -> dict | None:
    shop_id = settings.get("yookassa_shop_id", "")
    secret = settings.get("yookassa_secret_key", "")
    if not shop_id or not secret:
        return None
    resp = _get(f"https://api.yookassa.ru/v3/payments/{payment_id}", auth=(shop_id, secret))
    if resp.status_code != 200:
        return None
    data = _json(resp)
    return data or None


def _fetch_cryptobot_invoice(
    invoice_id: str, settings: dict[str, str]
) -> dict[str, Any] | None:
    token = settings.get("cryptobot_token", "")
    if not token:
        return None
    resp = _post(
        "https://pay.crypt.bot/api/getInvoices",
        json_body={
            "invoice_ids": [int(invoice_id)] if str(invoice_id).isdigit() else [invoice_id]
        },
        headers={"Crypto-Pay-API-Token": token},
    )
    data = _json(resp)
    items = (data.get("result") or {}).get("items") or []
    return items[0] if items and isinstance(items[0], dict) else None


def _check_cryptobot(invoice_id: str, settings: dict[str, str]) -> bool:
    invoice = _fetch_cryptobot_invoice(invoice_id, settings)
    return bool(invoice and invoice.get("status") == "paid")


# ---------------------------------------------------------------------------
# Webhooks
# ---------------------------------------------------------------------------

def _finalize(order: dict, payment_id: str, method: str) -> dict:
    db.mark_order_paid(int(order["id"]), payment_id=payment_id, method=method)
    return provisioning.fulfill_order(int(order["id"]), method=method)


def _amount_matches(order: dict, paid_amount: Any) -> bool:
    try:
        return abs(float(paid_amount) - float(order["total"])) < 0.01
    except (TypeError, ValueError):
        return False


def handle_yookassa(payload: dict, settings: dict[str, str], raw_body: bytes = b"") -> dict:
    payment = payload.get("object") or {}
    payment_id = str(payment.get("id") or "")
    if not payment_id:
        return {"ok": False, "error": "no payment id"}
    verified = _fetch_yookassa(payment_id, settings)
    if not verified or verified.get("status") != "succeeded":
        return {"ok": False, "error": "payment is not succeeded"}
    metadata = payment.get("metadata") or verified.get("metadata") or {}
    order = db.get_order_by_payment_id(payment_id)
    if not order and metadata.get("order_public_id"):
        order = db.get_order_by_public_id(str(metadata["order_public_id"]))
        if order:
            db.update_order(int(order["id"]), payment_id=payment_id)
    if not order:
        logger.warning("ЮKassa: заказ для платежа %s не найден", payment_id)
        return {"ok": True, "ignored": True}
    paid_value = ((verified.get("amount") or {}).get("value"))
    if paid_value is not None and not _amount_matches(order, paid_value):
        logger.critical("ЮKassa: сумма платежа %s не совпадает с заказом %s", paid_value, order["public_id"])
        return {"ok": True, "ignored": True, "mismatch": True}
    return {"ok": True, **(_finalize(order, payment_id, "yookassa") or {})}


def _cryptobot_signature_valid(raw_body: bytes, header: str, token: str) -> bool:
    if not header:
        return False
    secret = hashlib.sha256(token.encode("utf-8")).digest()
    expected = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.strip())


def handle_cryptobot(payload: dict, headers: dict, raw_body: bytes, settings: dict[str, str]) -> dict:
    token = settings.get("cryptobot_token", "")
    signature = headers.get("crypto-pay-api-signature") or headers.get("Crypto-Pay-Api-Signature") or ""
    if not signature or not _cryptobot_signature_valid(raw_body, signature, token):
        return {"ok": False, "error": "invalid signature"}
    if payload.get("update_type") != "invoice_paid":
        return {"ok": True, "ignored": True}
    invoice = payload.get("payload") or {}
    payment_id = str(invoice.get("invoice_id") or "")
    if not payment_id:
        return {"ok": False, "error": "no invoice id"}
    verified = _fetch_cryptobot_invoice(payment_id, settings)
    if not verified or verified.get("status") != "paid":
        return {"ok": False, "error": "invoice is not paid"}
    order = db.get_order_by_payment_id(payment_id)
    if not order:
        public_id = str(verified.get("payload") or "")
        if public_id:
            order = db.get_order_by_public_id(public_id)
            if order:
                db.update_order(int(order["id"]), payment_id=payment_id)
    if not order:
        return {"ok": True, "ignored": True}
    return {"ok": True, **(_finalize(order, payment_id, "cryptobot") or {})}


def _php_json(data: Any) -> str:
    # PHP json_encode по умолчанию экранирует слэши и unicode.
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return text.replace("/", "\\/")


def _heleket_signatures(
    payload: dict, api_key: str, raw_body: bytes = b""
) -> list[str]:
    variants: list[str] = []
    raw_variants: list[bytes] = []
    if raw_body:
        try:
            text = raw_body.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        if text:
            raw_variants.extend(
                [
                    re.sub(r',\s*"sign"\s*:\s*"(?:\\.|[^"\\])*"', "", text).encode("utf-8"),
                    re.sub(r'"sign"\s*:\s*"(?:\\.|[^"\\])*"\s*,?', "", text).encode("utf-8"),
                ]
            )
    for raw in raw_variants:
        variants.append(hashlib.md5(base64.b64encode(raw) + api_key.encode()).hexdigest())
    data = {k: v for k, v in payload.items() if k != "sign"}
    for encoder in (
        lambda d: json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True),
        lambda d: json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        _php_json,
    ):
        try:
            raw = encoder(data).encode("utf-8")
            variants.append(hashlib.md5(base64.b64encode(raw) + api_key.encode()).hexdigest())
        except Exception:
            continue
    return variants


def handle_heleket(payload: dict, settings: dict[str, str], raw_body: bytes = b"") -> dict:
    api_key = settings.get("heleket_api_key", "").strip()
    if not api_key:
        return {"ok": False, "error": "not configured"}
    sign = str(payload.get("sign") or "")
    if not sign:
        return {"ok": False, "error": "no signature"}
    candidates = _heleket_signatures(payload, api_key, raw_body)
    if not any(hmac.compare_digest(sign, candidate) for candidate in candidates):
        logger.warning("Heleket: неверная подпись вебхука")
        return {"ok": False, "error": "invalid signature"}
    if str(payload.get("status") or "") not in {"paid", "paid_over"}:
        return {"ok": True, "ignored": True}
    payment_id = str(payload.get("order_id") or "")
    order = db.get_order_by_payment_id(payment_id)
    if not order:
        return {"ok": True, "ignored": True}
    if payload.get("amount") is not None and not _amount_matches(order, payload.get("amount")):
        logger.critical("Heleket: сумма платежа не совпадает с заказом %s", order["public_id"])
        return {"ok": True, "ignored": True, "mismatch": True}
    return {"ok": True, **(_finalize(order, payment_id, "heleket") or {})}


def handle_platega(payload: dict, headers: dict, settings: dict[str, str]) -> dict:
    merchant = settings.get("platega_merchant_id", "")
    api_key = settings.get("platega_api_key", "")
    header_merchant = headers.get("X-MerchantId") or headers.get("x-merchantid")
    header_secret = headers.get("X-Secret") or headers.get("x-secret")
    if not merchant or not api_key:
        return {"ok": False, "error": "not configured"}
    if not header_merchant or not header_secret:
        return {"ok": False, "error": "no auth headers"}
    if not hmac.compare_digest(header_merchant, merchant) or not hmac.compare_digest(header_secret, api_key):
        return {"ok": False, "error": "invalid auth"}
    if str(payload.get("status") or "").upper() != "CONFIRMED":
        return {"ok": True, "ignored": True}
    payment_id = str(payload.get("id") or payload.get("transactionId") or "")
    order = db.get_order_by_payment_id(payment_id)
    if not order:
        public_id = str(payload.get("payload") or "")
        if public_id:
            order = db.get_order_by_public_id(public_id)
    if not order:
        return {"ok": True, "ignored": True}
    if payload.get("amount") is not None and not _amount_matches(order, payload.get("amount")):
        logger.critical("Platega: сумма платежа не совпадает с заказом %s", order["public_id"])
        return {"ok": True, "ignored": True, "mismatch": True}
    payment_id = payment_id or order.get("payment_id") or f"platega:{order['public_id']}"
    return {"ok": True, **(_finalize(order, payment_id, "platega") or {})}
