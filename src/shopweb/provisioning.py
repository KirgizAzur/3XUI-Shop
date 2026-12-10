"""Выдача и продление подписок, завершение заказов."""

from __future__ import annotations

import logging
import secrets
import sqlite3
from datetime import datetime, timezone

from . import db, xui
from .config import DATA_DIR
from .utils import slugify

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _unique_email(user: dict, host_name: str) -> str:
    domain = slugify(host_name or "shop", 20) + ".local"
    base = slugify(user.get("email", "user").split("@")[0], 16)
    for _ in range(50):
        candidate = f"w{user['id']}-{base}-{secrets.token_hex(3)}@{domain}"
        if len(candidate) > 64:
            candidate = f"w{user['id']}-{secrets.token_hex(4)}@{domain}"
        if not db.get_key_by_email(candidate):
            return candidate
    return f"w{user['id']}-{secrets.token_hex(8)}@{domain}"


def _base_expiry(key: dict | None) -> datetime:
    if not key:
        return _now()
    try:
        dt = datetime.fromisoformat(str(key["expiry_at"]).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(dt, _now())
    except (ValueError, KeyError):
        return _now()


def provision_purchase(order: dict) -> dict:
    """Создаёт/продлевает ключ по оплаченному заказу. Возвращает dict."""
    user = db.get_user(int(order["user_id"]))
    if not user:
        return {"ok": False, "error": "Пользователь не найден"}
    host = db.get_host(int(order["host_id"])) if order.get("host_id") else None
    if not host:
        return {"ok": False, "error": "Хост не найден — проверьте тариф"}
    if not host.get("is_active"):
        return {"ok": False, "error": "Хост отключён администратором"}

    months = int(order.get("months") or 0)
    if months <= 0:
        return {"ok": False, "error": "Некорректный срок подписки"}

    existing_key = None
    if order.get("key_id"):
        existing_key = db.get_key(int(order["key_id"]))
        if not existing_key:
            return {"ok": False, "error": "Ключ для продления не найден"}
        if int(existing_key["user_id"]) != int(user["id"]):
            return {"ok": False, "error": "Ключ принадлежит другому пользователю"}
        if int(existing_key["host_id"]) != int(host["id"]):
            return {"ok": False, "error": "Ключ относится к другому серверу"}

    if existing_key:
        email = existing_key["email"]
        client_uuid = existing_key.get("client_uuid") or ""
        sub_token = existing_key.get("sub_token") or ""
    else:
        email = _unique_email(user, host.get("name") or "shop")
        client_uuid = ""
        sub_token = ""

    base = _base_expiry(existing_key)
    new_expiry = xui.add_months(base, months)
    expiry_ms = int(new_expiry.timestamp() * 1000)

    try:
        result = xui.upsert_client(
            host,
            email=email,
            expiry_ms=expiry_ms,
            client_uuid=client_uuid,
            sub_token=sub_token,
        )
    except xui.PanelError as exc:
        logger.error("Ошибка панели при выдаче заказа %s: %s", order["public_id"], exc)
        return {"ok": False, "error": str(exc)}

    expiry_iso = new_expiry.isoformat(timespec="seconds")
    if existing_key:
        updated = db.update_key(
            int(existing_key["id"]),
            client_uuid=result["uuid"],
            sub_token=result["sub_token"],
            expiry_at=expiry_iso,
        )
        if not updated:
            return {"ok": False, "error": "Не удалось сохранить продление в базе"}
        key_id = int(existing_key["id"])
    else:
        key_id = db.create_key(
            user_id=int(user["id"]),
            host_id=int(host["id"]),
            client_uuid=result["uuid"],
            sub_token=result["sub_token"],
            email=email,
            expiry_at=expiry_iso,
            comment=f"Заказ {order['public_id']}",
        )
        if not key_id:
            return {"ok": False, "error": "Не удалось сохранить подписку в базе"}

    return {
        "ok": True,
        "key_id": key_id,
        "email": email,
        "client_uuid": result["uuid"],
        "sub_token": result["sub_token"],
        "expiry_at": expiry_iso,
    }


def _record_purchase_transaction(order: dict, method: str) -> None:
    payment_id = order.get("payment_id") or f"balance:{order['public_id']}"
    db.record_transaction(
        payment_id=payment_id,
        user_id=int(order["user_id"]),
        order_id=int(order["id"]),
        kind="purchase",
        amount=float(order["total"]),
        method=method or order.get("payment_method") or "manual",
        meta=order.get("public_id") or "",
    )


def _apply_promo(order: dict) -> None:
    code = (order.get("promo_code") or "").strip()
    if not code:
        return
    promo = db.get_promo(code)
    if not promo:
        return
    try:
        db.redeem_promo(int(promo["id"]), int(order["user_id"]), int(order["id"]))
    except sqlite3.Error:
        logger.exception("Не удалось зафиксировать промокод для заказа %s", order["public_id"])


def _credit_referral(order: dict) -> None:
    try:
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE orders SET referral_paid = 1 WHERE id = ? AND referral_paid = 0",
                (int(order["id"]),),
            )
            if cur.rowcount == 0:
                return
            row = conn.execute(
                "SELECT referred_by FROM users WHERE id = ?", (int(order["user_id"]),)
            ).fetchone()
            referrer = int(row["referred_by"]) if row and row["referred_by"] else 0
            if not referrer:
                return
            percent_row = conn.execute(
                "SELECT value FROM settings WHERE key = 'referral_percent'"
            ).fetchone()
            enabled_row = conn.execute(
                "SELECT value FROM settings WHERE key = 'referrals_enabled'"
            ).fetchone()
            enabled = (enabled_row["value"] if enabled_row else "1").strip().lower() in {"1", "true", "yes", "on"}
            if not enabled:
                return
            try:
                percent = float(percent_row["value"] if percent_row else 10)
            except (TypeError, ValueError):
                percent = 10.0
            reward = round(float(order["total"]) * percent / 100.0, 2)
            if reward <= 0:
                return
            conn.execute(
                "UPDATE users SET balance = balance + ?, referral_balance = referral_balance + ? WHERE id = ?",
                (reward, reward, referrer),
            )
            logger.info("Реферальное начисление %.2f пользователю %s", reward, referrer)
    except sqlite3.Error:
        logger.exception("Ошибка реферального начисления по заказу %s", order.get("public_id"))


def fulfill_order(order_id: int, *, method: str | None = None) -> dict:
    """Идемпотентно доводит оплаченный заказ до выдачи подписки."""
    order = db.get_order(order_id)
    if not order:
        return {"ok": False, "error": "Заказ не найден"}

    if order["status"] == "completed":
        return {"ok": True, "order": order, "already": True, "key_id": order.get("key_id")}

    if order["kind"] == "topup":
        credited = db.credit_topup(order_id)
        if credited:
            db.record_transaction(
                payment_id=order.get("payment_id") or f"topup:{order['public_id']}",
                user_id=int(order["user_id"]),
                order_id=order_id,
                kind="topup",
                amount=float(order["total"]),
                method=method or order.get("payment_method") or "manual",
                meta=order.get("public_id") or "",
            )
        db.complete_order(order_id)
        return {"ok": True, "order": db.get_order(order_id), "topup": True}

    if order["status"] in {"created", "awaiting_payment", "awaiting_confirmation"}:
        db.mark_order_paid(order_id, method=method)
    elif order["status"] == "failed":
        db.update_order(order_id, status="paid")

    claimed = db.claim_order(order_id)
    if not claimed:
        fresh = db.get_order(order_id)
        if fresh and fresh["status"] == "completed":
            return {"ok": True, "order": fresh, "already": True, "key_id": fresh.get("key_id")}
        if fresh and fresh["status"] == "provisioning":
            return {"ok": False, "error": "Выдача уже выполняется, подождите"}
        return {"ok": False, "error": f"Заказ в статусе «{fresh['status'] if fresh else '?'}», выдача невозможна"}

    order = db.get_order(order_id)
    try:
        result = provision_purchase(order)
    except Exception as exc:  # noqa: BLE001 - показываем администратору текст ошибки
        logger.exception("Непредвиденная ошибка выдачи заказа %s", order["public_id"])
        result = {"ok": False, "error": str(exc)}

    if not result.get("ok"):
        db.fail_order(order_id, result.get("error") or "Неизвестная ошибка")
        return {"ok": False, "error": result.get("error") or "Не удалось выдать подписку"}

    db.update_order(order_id, key_id=int(result["key_id"]))
    db.complete_order(order_id)
    order = db.get_order(order_id)
    _record_purchase_transaction(order, method or order.get("payment_method") or "manual")
    _apply_promo(order)
    _credit_referral(order)
    logger.info("Заказ %s выполнен, ключ %s", order["public_id"], result["key_id"])
    return {"ok": True, "order": order, "key_id": result["key_id"]}


def mark_paid_and_fulfill(
    order_id: int,
    *,
    payment_id: str | None = None,
    method: str = "manual",
) -> dict:
    db.mark_order_paid(order_id, payment_id=payment_id, method=method)
    return fulfill_order(order_id, method=method)


def retry_provision(order_id: int) -> dict:
    order = db.get_order(order_id)
    if not order:
        return {"ok": False, "error": "Заказ не найден"}
    if order["status"] == "provisioning":
        return {"ok": False, "error": "Выдача уже выполняется"}
    if order["status"] not in {"paid", "failed"}:
        return {"ok": False, "error": "Заказ ещё не оплачен"}
    if order["status"] == "failed":
        db.update_order(order_id, status="paid")
    return fulfill_order(order_id)


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
