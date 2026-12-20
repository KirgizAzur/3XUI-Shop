"""Выдача и продление подписок, завершение заказов."""

from __future__ import annotations

import hashlib
import hmac
import logging
import queue
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from . import db, notifications, pricing, xui
from .config import CLEANUP_ENABLED, DATA_DIR, SECRET_KEY
from .durations import (
    DEFAULT_DURATION_UNIT,
    add_duration,
    combine_durations,
    duration_to_months,
    normalize_duration,
)
from .utils import slugify, subscription_code

logger = logging.getLogger(__name__)
_expired_cleanup_started = False
_expired_cleanup_lock = threading.Lock()
RENEWAL_LOCK_TTL_SECONDS = 180
RENEWAL_LOCK_WAIT_SECONDS = 30

_fulfillment_queue: "queue.Queue[dict[str, Any]]" = queue.Queue()
_fulfillment_workers_started = False
_fulfillment_workers_lock = threading.Lock()
FULFILLMENT_WORKERS = 2


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _account_login(user: dict | None) -> str:
    """Логин аккаунта для email клиента (запасной вариант — часть email до @)."""
    raw = str((user or {}).get("username") or "").strip()
    if not raw:
        raw = str((user or {}).get("email") or "").strip().split("@", 1)[0]
    raw = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-._")
    return raw or f"user{int((user or {}).get('id') or 0)}"


def _client_email(login: str, token: str, domain: str) -> str:
    """Собирает email клиента «Логин-Идентификатор@домен» не длиннее 64 символов."""
    login = (login or "user").strip("-._") or "user"
    token = token or secrets.token_hex(6)
    max_local = max(8, 64 - 1 - len(domain))
    short_login = login[: max(1, max_local - 1 - len(token))].rstrip("-._") or "user"
    if len(short_login) + 1 + len(token) > max_local:
        token = token[: max(1, max_local - len(short_login) - 1)]
    return f"{short_login}-{token}@{domain}"


def _order_sub_token(order: dict) -> str:
    """Детерминированный subId для нового заказа (24 hex-символа).

    Зависит от секрета магазина и public_id заказа, поэтому повторная выдача
    того же заказа даёт тот же токен, ссылку и email клиента.
    """
    public_id = str(order.get("public_id") or "").strip()
    if not public_id:
        return secrets.token_hex(12)
    digest = hmac.new(
        SECRET_KEY.encode("utf-8"),
        f"shop-sub-token:{public_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest[:24]


def _order_email(
    user: dict,
    host_name: str,
    order: dict,
    *,
    sub_token: str | None = None,
) -> str:
    """Детерминированный email клиента: «Логин-KZ-XXXXXX@домен».

    Идентификатор — код подписки из subId (тот же, что в кабинете и админке:
    ``KZ-A139E4``). Повторная выдача заказа не создаёт дубль в панели.
    """
    domain = slugify(host_name or "shop", 20) + ".local"
    token = (sub_token or "").strip() or _order_sub_token(order)
    return _client_email(_account_login(user), subscription_code(token), domain)


def _unique_email(user: dict, host_name: str) -> str:
    domain = slugify(host_name or "shop", 20) + ".local"
    login = _account_login(user)
    for _ in range(50):
        candidate = _client_email(
            login, subscription_code(secrets.token_hex(12)), domain
        )
        if not db.get_key_by_email(candidate):
            return candidate
    return _client_email(login, subscription_code(secrets.token_hex(12)), domain)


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


def _pending_expiry() -> datetime:
    """Технический срок для клиента до первого подключения."""
    return _now() + timedelta(days=3650)


def _plan_limits(plan: dict[str, Any] | None) -> tuple[int, int, bool, str]:
    plan = plan or {}
    return (
        max(0, int(plan.get("device_limit") or 0)),
        max(0, int(plan.get("traffic_limit_gb") or 0)),
        bool(plan.get("start_on_first_use")),
        plan.get("device_limit_type") if plan.get("device_limit_type") in {"ip", "hwid"} else "ip",
    )


def _plan_traffic_assignment(
    plan: dict[str, Any] | None,
    duration_value: int,
    duration_unit: str,
) -> tuple[int, str, int, int]:
    """Возвращает (лимит сейчас, режим, квота за период, длительность периода в днях)."""
    plan = plan or {}
    limit = max(0, int(plan.get("traffic_limit_gb") or 0))
    mode = pricing.plan_traffic_mode(plan)
    if limit <= 0:
        return 0, mode, 0, 0
    if mode == "total":
        return pricing.effective_traffic_limit_gb(plan, duration_value, duration_unit), mode, limit, 0
    if mode == "periodic":
        return limit, mode, limit, pricing.traffic_period_days(plan)
    return limit, mode, limit, 0


def trial_availability(user: dict[str, Any] | None) -> dict[str, Any]:
    settings = db.get_settings()
    result: dict[str, Any] = {
        "available": False,
        "enabled": settings.get("trial_enabled") == "1",
        "reason": "",
        "host_name": "",
        "duration_value": 0,
        "duration_unit": "day",
        "traffic_limit_gb": 0,
        "device_limit": 0,
        "device_limit_type": "ip",
        "require_telegram": settings.get("trial_require_telegram") == "1",
    }
    if not result["enabled"]:
        result["reason"] = "Пробный период отключён"
        return result
    user = user or {}
    if user.get("trial_used_at"):
        result["reason"] = "Вы уже использовали пробный период"
        return result
    user_id = int(user.get("id") or 0)
    if user_id and (db.has_paid_purchase(user_id) or db.has_non_trial_key(user_id)):
        result["reason"] = "Пробный период доступен только пользователям без платной подписки"
        return result
    host_id = (settings.get("trial_host_id") or "").strip()
    host = db.get_host(int(host_id)) if host_id.isdigit() else None
    if not host or not host.get("is_active"):
        result["reason"] = "Сервер пробного периода недоступен"
        return result
    if result["require_telegram"] and not user.get("telegram_id"):
        result["reason"] = "Привяжите Telegram, чтобы получить пробный период"
        return result
    try:
        duration_value = max(1, min(3650, int(settings.get("trial_duration_value") or 3)))
    except ValueError:
        duration_value = 3
    duration_unit = settings.get("trial_duration_unit") or "day"
    if duration_unit not in {"hour", "day", "month", "year"}:
        duration_unit = "day"
    limit_type = settings.get("trial_device_limit_type") or "ip"
    result.update(
        {
            "available": True,
            "host_name": host.get("name") or "",
            "duration_value": duration_value,
            "duration_unit": duration_unit,
            "traffic_limit_gb": max(0, int(settings.get("trial_traffic_gb") or 0)),
            "device_limit": max(0, int(settings.get("trial_device_limit") or 0)),
            "device_limit_type": limit_type if limit_type in {"ip", "hwid"} else "ip",
        }
    )
    return result


def start_trial(user: dict[str, Any]) -> dict[str, Any]:
    info = trial_availability(user)
    if not info["available"]:
        return {"ok": False, "error": info["reason"]}
    user_id = int(user["id"])
    if not db.claim_trial(user_id, _now().isoformat(timespec="seconds")):
        return {"ok": False, "error": "Вы уже использовали пробный период"}
    settings = db.get_settings()
    host = db.get_host(int(settings["trial_host_id"]))
    if not host:
        db.update_user(user_id, trial_used_at=None)
        return {"ok": False, "error": "Сервер пробного периода недоступен"}
    duration_value = int(info["duration_value"])
    duration_unit = str(info["duration_unit"])
    months = max(1, round(duration_to_months(duration_value, duration_unit)))
    order = db.create_order(
        user_id=user_id,
        kind="purchase",
        amount=0,
        discount=0,
        total=0,
        host_id=int(host["id"]),
        months=months,
        duration_value=duration_value,
        duration_unit=duration_unit,
        email=user.get("email") or "",
        payment_method="trial",
        status="paid",
        payment_id=f"trial:{user_id}:{_now().strftime('%Y%m%d%H%M%S')}",
    )
    if not order:
        db.update_user(user_id, trial_used_at=None)
        return {"ok": False, "error": "Не удалось создать заказ пробного периода"}
    result = fulfill_order(int(order["id"]), method="trial")
    if not result.get("ok"):
        db.update_user(user_id, trial_used_at=None)
        db.fail_order(int(order["id"]), result.get("error") or "Ошибка выдачи пробного периода")
        return {"ok": False, "error": result.get("error") or "Ошибка выдачи пробного периода"}
    key_id = int(result["key_id"])
    db.update_key(key_id, title="Пробный период", comment="Пробный период")
    return {"ok": True, "key_id": key_id}


def _provision_purchase(order: dict) -> dict:
    """Создаёт/продлевает ключ по оплаченному заказу. Возвращает dict."""
    user = db.get_user(int(order["user_id"]))
    if not user:
        return {"ok": False, "error": "Пользователь не найден"}
    host = db.get_host(int(order["host_id"])) if order.get("host_id") else None
    if not host:
        return {"ok": False, "error": "Хост не найден — проверьте тариф"}
    if not host.get("is_active"):
        return {"ok": False, "error": "Хост отключён администратором"}

    duration_value = int(order.get("duration_value") or 0)
    duration_unit = order.get("duration_unit") or DEFAULT_DURATION_UNIT
    if duration_value <= 0:
        duration_value = int(order.get("months") or 0)
        duration_unit = DEFAULT_DURATION_UNIT
    duration_value, duration_unit = normalize_duration(duration_value, duration_unit)
    if duration_value <= 0:
        return {"ok": False, "error": "Некорректный срок подписки"}

    plan = db.get_plan(int(order["plan_id"])) if order.get("plan_id") else None
    if order.get("payment_method") != "trial" and not plan:
        return {"ok": False, "error": "Тариф заказа не найден — выдача невозможна"}
    if order.get("payment_method") == "trial":
        settings = db.get_settings()
        device_limit = max(0, int(settings.get("trial_device_limit") or 0))
        traffic_limit_gb = max(0, int(settings.get("trial_traffic_gb") or 0))
        traffic_mode = "fixed"
        traffic_quota_gb = traffic_limit_gb
        traffic_period_days = 0
        start_on_first_use = False
        device_limit_type = (
            settings.get("trial_device_limit_type")
            if settings.get("trial_device_limit_type") in {"ip", "hwid"}
            else "ip"
        )
    else:
        device_limit, _, start_on_first_use, device_limit_type = _plan_limits(plan)
        (
            traffic_limit_gb,
            traffic_mode,
            traffic_quota_gb,
            traffic_period_days,
        ) = _plan_traffic_assignment(
            plan, duration_value, duration_unit
        )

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
        existing_limit_type = existing_key.get("device_limit_type")
        if existing_limit_type in {"ip", "hwid"}:
            device_limit_type = existing_limit_type
    else:
        client_uuid = ""
        sub_token = _order_sub_token(order)
        email = _order_email(
            user, host.get("name") or "shop", order, sub_token=sub_token
        )

    renewal_mode = "reset"
    if existing_key and plan:
        renewal_mode = (
            plan.get("traffic_renewal_mode")
            if plan.get("traffic_renewal_mode") in {"reset", "carry"}
            else "reset"
        )
        if renewal_mode == "carry" and traffic_limit_gb > 0:
            old_limit = max(0, int(existing_key.get("traffic_limit_gb") or 0))
            if old_limit > 0:
                traffic_limit_gb += old_limit

    pending_activation = 0
    pending_months = 0
    pending_duration_value = 0
    pending_duration_unit = duration_unit
    if existing_key and existing_key.get("pending_activation"):
        pending_activation = 1
        pending_duration_value, pending_duration_unit = combine_durations(
            existing_key.get("pending_duration_value") or existing_key.get("pending_months") or 1,
            existing_key.get("pending_duration_unit") or DEFAULT_DURATION_UNIT,
            duration_value,
            duration_unit,
        )
        if plan and renewal_mode == "reset":
            if traffic_mode == "total":
                traffic_limit_gb = pricing.effective_traffic_limit_gb(
                    plan, pending_duration_value, pending_duration_unit
                )
            else:
                traffic_limit_gb = traffic_quota_gb
        pending_months = max(1, round(duration_to_months(pending_duration_value, pending_duration_unit)))
        try:
            new_expiry = datetime.fromisoformat(
                str(existing_key["expiry_at"]).replace("Z", "+00:00")
            )
        except (TypeError, ValueError):
            new_expiry = _pending_expiry()
        if new_expiry.tzinfo is None:
            new_expiry = new_expiry.replace(tzinfo=timezone.utc)
    elif existing_key:
        base = _base_expiry(existing_key)
        new_expiry = add_duration(base, duration_value, duration_unit)
    elif start_on_first_use:
        new_expiry = _pending_expiry()
        pending_activation = 1
        pending_duration_value = duration_value
        pending_duration_unit = duration_unit
        pending_months = max(1, round(duration_to_months(duration_value, duration_unit)))
    else:
        new_expiry = add_duration(_now(), duration_value, duration_unit)

    traffic_period_started_at = None
    if traffic_mode == "periodic" and not pending_activation:
        traffic_period_started_at = _now().isoformat(timespec="seconds")

    expiry_ms = int(new_expiry.timestamp() * 1000)

    try:
        result = xui.upsert_client(
            host,
            email=email,
            expiry_ms=expiry_ms,
            client_uuid=client_uuid,
            sub_token=sub_token,
            device_limit=device_limit,
            device_limit_type=device_limit_type,
            traffic_limit_gb=traffic_limit_gb,
        )
    except xui.PanelError as exc:
        logger.error("Ошибка панели при выдаче заказа %s: %s", order["public_id"], exc)
        return {"ok": False, "error": str(exc)}

    if existing_key and renewal_mode == "reset":
        try:
            xui.reset_client_traffic(host, email)
        except xui.PanelError as exc:
            logger.warning(
                "Не удалось сбросить счётчик трафика при продлении %s: %s",
                existing_key.get("id"),
                exc,
            )

    expiry_iso = new_expiry.isoformat(timespec="seconds")
    if existing_key:
        updated = db.update_key(
            int(existing_key["id"]),
            client_uuid=result["uuid"],
            sub_token=result["sub_token"],
            expiry_at=expiry_iso,
            device_limit=device_limit,
            traffic_limit_gb=traffic_limit_gb,
            traffic_mode=traffic_mode,
            traffic_quota_gb=traffic_quota_gb,
            traffic_period_days=traffic_period_days,
            traffic_period_started_at=traffic_period_started_at,
            pending_activation=pending_activation,
            pending_months=pending_months,
            pending_duration_value=pending_duration_value,
            pending_duration_unit=pending_duration_unit,
            plan_id=int(order["plan_id"]) if order.get("plan_id") else None,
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
            device_limit=device_limit,
            device_limit_type=(
                device_limit_type if order.get("payment_method") == "trial" else None
            ),
            traffic_limit_gb=traffic_limit_gb,
            traffic_mode=traffic_mode,
            traffic_quota_gb=traffic_quota_gb,
            traffic_period_days=traffic_period_days,
            traffic_period_started_at=traffic_period_started_at,
            is_trial=1 if order.get("payment_method") == "trial" else 0,
            pending_activation=pending_activation,
            pending_months=pending_months,
            pending_duration_value=pending_duration_value,
            pending_duration_unit=pending_duration_unit,
            plan_id=int(order["plan_id"]) if order.get("plan_id") else None,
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
        "pending_activation": bool(pending_activation),
    }


def provision_purchase(order: dict) -> dict:
    """Продление выполняется под блокировкой ключа, чтобы параллельные оплаты
    одной подписки не перезаписывали срок друг друга.

    Второе продление ждёт завершения первого и затем читает уже обновлённый
    срок. Если ожидание затянулось, заказ завершается ошибкой (его можно
    повторить), а не теряет оплаченный период молча.
    """
    key_id = int(order.get("key_id") or 0)
    if not key_id or not db.get_key(key_id):
        return _provision_purchase(order)
    deadline = time.monotonic() + RENEWAL_LOCK_WAIT_SECONDS
    while True:
        if db.acquire_key_renewal_lock(key_id, RENEWAL_LOCK_TTL_SECONDS):
            break
        if time.monotonic() >= deadline:
            logger.warning(
                "Продление ключа #%s уже выполняется, заказ %s не получил блокировку",
                key_id,
                order.get("public_id"),
            )
            return {
                "ok": False,
                "error": "Эта подписка уже продлевается другим платежом. Повторите выдачу заказа чуть позже.",
            }
        time.sleep(0.25)
    try:
        return _provision_purchase(order)
    finally:
        try:
            db.release_key_renewal_lock(key_id)
        except Exception:
            logger.exception("Не удалось снять блокировку продления ключа #%s", key_id)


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


def _referral_percent_for_referrer(conn, referrer_id: int, settings: dict[str, str]) -> float:
    try:
        base = max(0.0, min(100.0, float(settings.get("referral_percent") or 10)))
    except (TypeError, ValueError):
        base = 10.0
    count = int(
        conn.execute(
            "SELECT COUNT(*) FROM users WHERE referred_by = ?", (int(referrer_id),)
        ).fetchone()[0]
    )
    tiers: list[tuple[int, float]] = []
    for index in (1, 2, 3):
        try:
            threshold = int(settings.get(f"referral_tier{index}_count") or 0)
            percent = float(settings.get(f"referral_tier{index}_percent") or 0)
        except (TypeError, ValueError):
            continue
        if threshold > 0 and percent > 0:
            tiers.append((threshold, max(0.0, min(100.0, percent))))
    percent = base
    for threshold, tier_percent in sorted(tiers):
        if count >= threshold:
            percent = tier_percent
    return percent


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
            settings_rows = conn.execute(
                "SELECT key, value FROM settings WHERE key IN "
                "('referrals_enabled', 'referral_percent', "
                "'referral_tier1_count', 'referral_tier1_percent', "
                "'referral_tier2_count', 'referral_tier2_percent', "
                "'referral_tier3_count', 'referral_tier3_percent')"
            ).fetchall()
            settings = {str(item["key"]): str(item["value"] or "") for item in settings_rows}
            enabled = settings.get("referrals_enabled", "1").strip().lower() in {
                "1", "true", "yes", "on"
            }
            if not enabled:
                return
            percent = _referral_percent_for_referrer(conn, referrer, settings)
            reward = round(float(order.get("total") or 0) * percent / 100.0, 2)
            if reward <= 0:
                return
            conn.execute(
                "UPDATE users SET balance = balance + ?, "
                "referral_balance = referral_balance + ? WHERE id = ?",
                (reward, reward, referrer),
            )
            logger.info(
                "Реферальное начисление %.2f (%.1f%%) пользователю %s",
                reward,
                percent,
                referrer,
            )
    except sqlite3.Error:
        logger.exception("Ошибка реферального начисления по заказу %s", order.get("public_id"))


def cleanup_expired_keys(grace_hours: int = 24) -> dict[str, int]:
    """Удаляет подписки, истёкшие более grace_hours назад, из базы и 3x-ui."""
    cutoff = (_now() - timedelta(hours=grace_hours)).isoformat(timespec="seconds")
    keys = db.keys_expired_before(cutoff)
    deleted = 0
    panel_failed = 0
    for key in keys:
        host = db.get_host(int(key["host_id"])) if key.get("host_id") else None
        if host:
            try:
                if not xui.delete_client(
                    host,
                    key.get("email") or "",
                    key.get("client_uuid") or "",
                ):
                    panel_failed += 1
                    logger.warning(
                        "Не удалось удалить клиента %s из панели, удаляю из базы",
                        key.get("email"),
                    )
            except Exception:
                panel_failed += 1
                logger.exception(
                    "Ошибка панели при удалении истёкшей подписки %s", key.get("id")
                )
        db.clear_order_key_reference(int(key["id"]))
        db.delete_key(int(key["id"]))
        deleted += 1
    if deleted or panel_failed:
        logger.info(
            "Очистка истёкших подписок: удалено %s, ошибок панели %s",
            deleted,
            panel_failed,
        )
    return {"deleted": deleted, "panel_failed": panel_failed}


AUTO_RENEW_WINDOW = timedelta(hours=24)
AUTO_RENEW_RETRY = timedelta(hours=1)
EXPIRY_NOTIFY_WINDOW = timedelta(hours=24)


def _auto_renew_key(key: dict[str, Any], plan: dict[str, Any], host: dict[str, Any]) -> dict:
    user = db.get_user(int(key["user_id"]))
    if not user:
        return {"ok": False, "skipped": True, "error": "Пользователь не найден"}
    if not plan.get("is_active") or not plan.get("host_active"):
        return {"ok": False, "skipped": True, "error": "Тариф или сервер отключён"}
    price = round(float(plan.get("price") or 0), 2)
    if price < 0:
        return {"ok": False, "skipped": True, "error": "Некорректная цена тарифа"}
    duration_value = int(plan.get("duration_value") or 0)
    duration_unit = plan.get("duration_unit") or DEFAULT_DURATION_UNIT
    if duration_value <= 0:
        duration_value = int(plan.get("months") or 0)
        duration_unit = DEFAULT_DURATION_UNIT
    duration_value, duration_unit = normalize_duration(duration_value, duration_unit)
    if duration_value <= 0:
        return {"ok": False, "skipped": True, "error": "Некорректный срок тарифа"}

    balance = round(float(user.get("balance") or 0), 2)
    if balance + 0.0001 < price:
        return {"ok": False, "skipped": True, "error": "Недостаточно средств на балансе"}

    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=price,
        discount=0,
        total=price,
        plan_id=int(plan["id"]),
        host_id=int(host["id"]),
        key_id=int(key["id"]),
        months=max(1, round(duration_to_months(duration_value, duration_unit))),
        duration_value=duration_value,
        duration_unit=duration_unit,
        email=user.get("email") or "",
        payment_method="balance",
        status="created",
    )
    if not order:
        return {"ok": False, "skipped": False, "error": "Не удалось создать заказ"}

    charged = False
    try:
        if price > 0:
            balance_after = db.adjust_balance(int(user["id"]), -price)
            if balance_after is None:
                db.fail_order(int(order["id"]), "Недостаточно средств на балансе")
                return {"ok": False, "skipped": True, "error": "Недостаточно средств на балансе"}
            charged = True
        paid = db.mark_order_paid(
            int(order["id"]),
            payment_id=f"auto:{order['public_id']}",
            method="balance",
        )
        if not paid:
            raise RuntimeError("Не удалось отметить заказ оплаченным")
        result = fulfill_order(int(order["id"]), method="balance")
        if not result.get("ok"):
            raise RuntimeError(result.get("error") or "Не удалось выдать подписку")
        return {"ok": True, "order_id": int(order["id"]), "key_id": int(key["id"])}
    except Exception as exc:  # noqa: BLE001 - ошибка фонового продления
        fresh = db.get_order(int(order["id"]))
        if fresh and fresh.get("status") == "completed":
            logger.warning(
                "Автопродление подписки %s завершилось, но дало ошибку после выдачи: %s",
                key.get("id"),
                exc,
            )
            return {"ok": True, "order_id": int(order["id"]), "key_id": int(key["id"])}
        if charged:
            db.adjust_balance(int(user["id"]), price)
        try:
            db.fail_order(int(order["id"]), str(exc))
        except Exception:
            logger.exception("Не удалось пометить авто-заказ %s ошибочным", order.get("id"))
        logger.exception("Ошибка автопродления подписки %s: %s", key.get("id"), exc)
        return {"ok": False, "skipped": False, "error": str(exc)}


def auto_renew_keys(now: datetime | None = None) -> dict[str, int]:
    """Продлевает подписки с включённым автопродлением за сутки до конца."""
    current = now or _now()
    now_iso = current.isoformat(timespec="seconds")
    cutoff_iso = (current + AUTO_RENEW_WINDOW).isoformat(timespec="seconds")
    retry_before_iso = (current - AUTO_RENEW_RETRY).isoformat(timespec="seconds")
    expired_since_iso = (current - timedelta(days=1)).isoformat(timespec="seconds")
    keys = db.keys_due_auto_renew(
        now_iso, cutoff_iso, retry_before_iso, expired_since_iso
    )
    renewed = skipped = failed = 0
    for key in keys:
        if not db.claim_auto_renew_attempt(int(key["id"]), now_iso, retry_before_iso):
            continue
        host = db.get_host(int(key["host_id"])) if key.get("host_id") else None
        plan = db.get_plan(int(key["plan_id"])) if key.get("plan_id") else None
        if not host or not plan:
            skipped += 1
            logger.warning("Автопродление подписки %s: нет сервера или тарифа", key.get("id"))
            continue
        result = _auto_renew_key(key, plan, host)
        if result.get("ok"):
            renewed += 1
            logger.info("Автопродление подписки %s выполнено", key.get("id"))
        elif result.get("skipped"):
            skipped += 1
            logger.info(
                "Автопродление подписки %s пропущено: %s",
                key.get("id"),
                result.get("error"),
            )
        else:
            failed += 1
    return {"renewed": renewed, "skipped": skipped, "failed": failed}


def sync_plan_device_limit_type(plan_id: int, limit_type: str) -> dict[str, Any]:
    """Применяет тип лимита тарифа к существующим подпискам в 3x-ui.

    Ключи с явно заданным device_limit_type считаются ручным исключением и не трогаются.
    """
    if limit_type not in {"ip", "hwid"}:
        return {"total": 0, "updated": 0, "errors": []}
    plan = db.get_plan(int(plan_id))
    if not plan:
        return {"total": 0, "updated": 0, "errors": ["Тариф не найден"]}
    keys = db.keys_for_plan(int(plan_id))
    updated = 0
    errors: list[str] = []
    hosts: dict[int, dict | None] = {}
    for key in keys:
        if key.get("pending_activation"):
            continue
        if key.get("device_limit_type") in {"ip", "hwid"}:
            continue
        host_id = int(key["host_id"])
        if host_id not in hosts:
            hosts[host_id] = db.get_host(host_id)
        host = hosts[host_id]
        if not host:
            errors.append(f"Ключ #{key['id']}: сервер не найден")
            continue
        try:
            xui.upsert_client(
                host,
                email=key["email"],
                client_uuid=key.get("client_uuid") or "",
                sub_token=key.get("sub_token") or "",
                device_limit=int(key.get("device_limit") or 0),
                device_limit_type=limit_type,
                traffic_limit_gb=None,
            )
            updated += 1
        except xui.PanelError as exc:
            errors.append(f"Ключ #{key['id']}: {exc}")
    return {"total": len(keys), "updated": updated, "errors": errors}


def recover_stuck_provisioning_orders(now: datetime | None = None) -> dict[str, int]:
    """Повторно запускает заказы, зависшие в статусе provisioning."""
    current = now or _now()
    cutoff = (current - timedelta(minutes=15)).isoformat(timespec="seconds")
    orders = db.reset_stuck_provisioning(cutoff)
    recovered = failed = 0
    for order in orders:
        result = fulfill_order(int(order["id"]))
        if result.get("ok"):
            recovered += 1
            logger.warning("Зависший заказ %s восстановлен", order.get("public_id"))
        else:
            failed += 1
            fresh = db.get_order(int(order["id"])) or order
            if (
                fresh.get("payment_method") == "balance"
                and float(fresh.get("total") or 0) > 0
            ):
                try:
                    db.adjust_balance(
                        int(fresh["user_id"]), float(fresh.get("total") or 0)
                    )
                    message = (
                        f"{result.get('error') or 'Ошибка выдачи подписки'} "
                        "Средства возвращены на баланс."
                    )
                    db.fail_order(int(order["id"]), message)
                except Exception:
                    logger.exception(
                        "Не удалось вернуть баланс за зависший заказ %s",
                        order.get("public_id"),
                    )
    return {"recovered": recovered, "failed": failed}


def notify_expiring_keys(now: datetime | None = None) -> dict[str, int]:
    """Отправляет пользователям предупреждение об окончании подписки за 24 часа."""
    current = now or _now()
    now_iso = current.isoformat(timespec="seconds")
    cutoff_iso = (current + EXPIRY_NOTIFY_WINDOW).isoformat(timespec="seconds")
    keys = db.keys_due_expiry_notification(now_iso, cutoff_iso)
    sent = failed = 0
    for key in keys:
        try:
            if notifications.notify_key_expiry(key):
                db.update_key(int(key["id"]), notified_expiry_at=str(key["expiry_at"]))
                sent += 1
            else:
                failed += 1
        except Exception:
            failed += 1
            logger.exception("Ошибка уведомления об окончании подписки %s", key.get("id"))
    return {"sent": sent, "failed": failed}


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def next_traffic_reset_at(
    key: dict[str, Any], now: datetime | None = None
) -> datetime | None:
    """Когда трафик периодического тарифа сбросится в следующий раз."""
    if key.get("traffic_mode") != "periodic" or key.get("pending_activation"):
        return None
    days = max(0, int(key.get("traffic_period_days") or 0))
    started = _parse_iso_datetime(key.get("traffic_period_started_at"))
    if days <= 0 or not started:
        return None
    current = now or _now()
    period_seconds = days * 86400
    elapsed = max(0.0, (current - started).total_seconds())
    periods = int(elapsed // period_seconds)
    if periods > 0 and elapsed >= periods * period_seconds and started + timedelta(days=days * periods) <= current:
        return started + timedelta(days=days * (periods + 1))
    return started + timedelta(days=days)


def reset_periodic_traffic(now: datetime | None = None) -> dict[str, int]:
    """Сбрасывает трафик ключей с режимом periodic после каждого базового периода."""
    current = now or _now()
    now_iso = current.isoformat(timespec="seconds")
    reset = failed = 0
    for key in db.periodic_traffic_keys(now_iso):
        started = _parse_iso_datetime(key.get("traffic_period_started_at"))
        days = max(0, int(key.get("traffic_period_days") or 0))
        quota = max(0, int(key.get("traffic_quota_gb") or 0))
        if not started or days <= 0 or quota <= 0:
            continue
        period_seconds = days * 86400
        elapsed = (current - started).total_seconds()
        periods = int(elapsed // period_seconds)
        if periods < 1:
            continue
        period_start = started + timedelta(days=days * periods)
        host = db.get_host(int(key["host_id"])) if key.get("host_id") else None
        if not host:
            failed += 1
            logger.warning("Сброс трафика подписки %s: сервер не найден", key.get("id"))
            continue
        plan = db.get_plan(int(key["plan_id"])) if key.get("plan_id") else None
        limit_type = key.get("device_limit_type")
        if limit_type not in {"ip", "hwid"}:
            limit_type = _plan_limits(plan)[3] if plan else "ip"
        try:
            xui.upsert_client(
                host,
                email=key["email"],
                expiry_ms=xui.ms_from_iso(
                    str(key["expiry_at"]),
                    unlimited=db.is_unlimited_expiry(key.get("expiry_at")),
                ),
                client_uuid=key.get("client_uuid") or "",
                sub_token=key.get("sub_token") or "",
                device_limit=int(key.get("device_limit") or 0),
                device_limit_type=limit_type,
                traffic_limit_gb=quota,
            )
            xui.reset_client_traffic(host, key["email"])
        except Exception:  # noqa: BLE001 - сбой панели не должен ронять воркер
            failed += 1
            logger.exception("Не удалось сбросить трафик подписки %s", key.get("id"))
            continue
        db.update_key(
            int(key["id"]),
            traffic_limit_gb=quota,
            traffic_period_started_at=period_start.isoformat(timespec="seconds"),
        )
        reset += 1
    if reset or failed:
        logger.info("Периодический сброс трафика: сброшено %s, ошибок %s", reset, failed)
    return {"reset": reset, "failed": failed}


def _expired_cleanup_loop() -> None:
    while True:
        try:
            auto_renew_keys()
        except Exception:
            logger.exception("Ошибка фонового автопродления подписок")
        try:
            notify_expiring_keys()
        except Exception:
            logger.exception("Ошибка уведомлений об окончании подписок")
        try:
            reset_periodic_traffic()
        except Exception:
            logger.exception("Ошибка периодического сброса трафика")
        try:
            recover_stuck_provisioning_orders()
        except Exception:
            logger.exception("Ошибка восстановления зависших выдач")
        try:
            cleanup_expired_keys()
        except Exception:
            logger.exception("Ошибка фоновой очистки истёкших подписок")
        time.sleep(900)


def start_expired_keys_cleanup() -> None:
    if not CLEANUP_ENABLED:
        return
    global _expired_cleanup_started
    with _expired_cleanup_lock:
        if _expired_cleanup_started:
            return
        _expired_cleanup_started = True
    threading.Thread(
        target=_expired_cleanup_loop,
        name="expired-keys-cleanup",
        daemon=True,
    ).start()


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
        completed = db.get_order(order_id)
        if completed and credited:
            notifications.notify_topup(completed)
        return {"ok": True, "order": completed, "topup": True}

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

    return _complete_claimed_order(order_id, method=method)


def _complete_claimed_order(
    order_id: int,
    *,
    method: str | None = None,
    refund_on_failure: bool = False,
) -> dict:
    """Выдаёт подписку по уже захваченному заказу (статус provisioning)."""
    order = db.get_order(order_id)
    if not order:
        return {"ok": False, "error": "Заказ не найден"}
    try:
        result = provision_purchase(order)
    except Exception as exc:  # noqa: BLE001 - показываем администратору текст ошибки
        logger.exception("Непредвиденная ошибка выдачи заказа %s", order["public_id"])
        result = {"ok": False, "error": str(exc)}

    if not result.get("ok"):
        error_text = result.get("error") or "Неизвестная ошибка"
        if refund_on_failure and order.get("payment_method") == "balance":
            try:
                refunded = db.adjust_balance(
                    int(order["user_id"]), float(order.get("total") or 0)
                )
                if refunded is not None:
                    error_text += " Средства возвращены на баланс."
            except Exception:
                logger.exception(
                    "Не удалось вернуть баланс за заказ %s", order.get("public_id")
                )
        db.fail_order(order_id, error_text)
        notifications.notify_admin_problem(
            "provision_failed",
            "Ошибка выдачи подписки",
            f"Заказ {order.get('public_id') or order_id}\n"
            f"Пользователь: {order.get('user_username') or order.get('user_email') or order.get('user_id')}\n"
            f"Сумма: {order.get('total')} ₽\nОшибка: {error_text}",
            dedupe_key=f"provision_failed:{order_id}",
            cooldown_seconds=1800,
            link_path=f"/admin/orders/{order_id}",
        )
        return {"ok": False, "error": error_text}

    key_row = db.get_key(int(result["key_id"])) or {}
    key_code = subscription_code(
        key_row.get("sub_token") or result.get("sub_token"), int(result["key_id"])
    )
    db.update_order(
        order_id,
        key_id=int(result["key_id"]),
        subscription_code=key_code,
    )
    db.complete_order(order_id)
    order = db.get_order(order_id)
    _record_purchase_transaction(order, method or order.get("payment_method") or "manual")
    _apply_promo(order)
    _credit_referral(order)
    if order.get("payment_method") == "trial":
        notifications.notify_trial(order)
    else:
        notifications.notify_purchase(order)
    logger.info("Заказ %s выполнен, ключ %s", order["public_id"], result["key_id"])
    return {"ok": True, "order": order, "key_id": result["key_id"]}


def wait_for_fulfillment_idle(timeout: float = 10.0) -> bool:
    """Ждёт завершения всех задач фоновой выдачи (используется в тестах)."""
    deadline = time.monotonic() + timeout
    while _fulfillment_queue.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.02)
    return _fulfillment_queue.unfinished_tasks == 0


def _ensure_fulfillment_workers() -> None:
    global _fulfillment_workers_started
    if _fulfillment_workers_started:
        return
    with _fulfillment_workers_lock:
        if _fulfillment_workers_started:
            return
        for index in range(FULFILLMENT_WORKERS):
            threading.Thread(
                target=_fulfillment_worker_loop,
                name=f"fulfillment-worker-{index + 1}",
                daemon=True,
            ).start()
        _fulfillment_workers_started = True


def _fulfillment_worker_loop() -> None:
    while True:
        job = _fulfillment_queue.get()
        try:
            _run_fulfillment_job(job)
        except Exception:
            logger.exception("Ошибка фоновой выдачи заказа %s", job.get("order_id"))
        finally:
            _fulfillment_queue.task_done()


def _run_fulfillment_job(job: dict[str, Any]) -> None:
    order_id = int(job["order_id"])
    method = job.get("method")
    refund_on_failure = bool(job.get("refund_on_failure"))
    try:
        result = _complete_claimed_order(
            order_id, method=method, refund_on_failure=refund_on_failure
        )
        if not result.get("ok"):
            logger.warning(
                "Фоновая выдача заказа #%s завершилась ошибкой: %s",
                order_id,
                result.get("error"),
            )
        return
    except Exception:  # noqa: BLE001 - заказ не должен зависать в provisioning
        logger.exception("Непредвиденная ошибка фоновой выдачи заказа #%s", order_id)
    order = db.get_order(order_id)
    if not order or order.get("status") in {"completed", "failed", "cancelled"}:
        return
    error_text = "Внутренняя ошибка выдачи подписки. Администратор уже уведомлён."
    if refund_on_failure and order.get("payment_method") == "balance":
        try:
            db.adjust_balance(int(order["user_id"]), float(order.get("total") or 0))
            error_text += " Средства возвращены на баланс."
        except Exception:
            logger.exception("Не удалось вернуть баланс за заказ #%s", order_id)
    db.fail_order(order_id, error_text)
    notifications.notify_admin_problem(
        "provision_failed",
        "Ошибка выдачи подписки",
        f"Заказ {order.get('public_id') or order_id}\n"
        f"Ошибка: {error_text}",
        dedupe_key=f"provision_failed:{order_id}",
        cooldown_seconds=1800,
        link_path=f"/admin/orders/{order_id}",
    )


def queue_fulfillment(
    order_id: int,
    *,
    method: str | None = None,
    payment_id: str | None = None,
    refund_on_failure: bool = False,
) -> dict:
    """Захватывает заказ и запускает выдачу в фоне, не заставляя страницу ждать
    3x-ui. Заказ сразу получает статус provisioning и опрашивается на странице
    заказа; при ошибке он становится failed (баланс возвращается при
    refund_on_failure).
    """
    order = db.get_order(order_id)
    if not order:
        return {"ok": False, "error": "Заказ не найден"}
    if order["kind"] == "topup":
        return fulfill_order(order_id, method=method)
    if order["status"] == "completed":
        return {"ok": True, "order": order, "already": True, "key_id": order.get("key_id")}
    if order["status"] == "provisioning":
        return {"ok": True, "queued": True, "already": True, "order": order}

    pay_method = method or order.get("payment_method") or "manual"
    if order["status"] in {"created", "awaiting_payment", "awaiting_confirmation", "cancelled"}:
        db.mark_order_paid(
            order_id,
            payment_id=payment_id or order.get("payment_id") or f"{pay_method}:{order['public_id']}",
            method=pay_method,
        )
    elif order["status"] == "failed":
        db.update_order(order_id, status="paid")

    if not db.claim_order(order_id):
        fresh = db.get_order(order_id)
        if fresh and fresh["status"] == "completed":
            return {"ok": True, "order": fresh, "already": True, "key_id": fresh.get("key_id")}
        if fresh and fresh["status"] == "provisioning":
            return {"ok": True, "queued": True, "already": True, "order": fresh}
        return {
            "ok": False,
            "error": f"Заказ в статусе «{fresh['status'] if fresh else '?'}», выдача невозможна",
        }

    _ensure_fulfillment_workers()
    _fulfillment_queue.put(
        {
            "order_id": int(order_id),
            "method": method,
            "refund_on_failure": bool(refund_on_failure),
        }
    )
    fresh = db.get_order(order_id)
    return {"ok": True, "queued": True, "order": fresh}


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


# ---------------------------------------------------------------------------
# Активация подписок со стартом после первого подключения
# ---------------------------------------------------------------------------

_worker_started = False


def _traffic_used(host: dict[str, Any], email: str) -> int:
    try:
        return xui.traffic_used(host, email)
    except xui.PanelError:
        return 0


def activate_pending_key(key: dict[str, Any]) -> bool:
    host = db.get_host(int(key["host_id"]))
    if not host:
        return False
    if _traffic_used(host, key["email"]) <= 0:
        try:
            last_online = xui.client_last_online(host, key["email"])
        except xui.PanelError:
            last_online = 0
        if last_online <= 0:
            return False
    duration_value = int(key.get("pending_duration_value") or 0)
    duration_unit = key.get("pending_duration_unit") or DEFAULT_DURATION_UNIT
    if duration_value <= 0:
        duration_value = int(key.get("pending_months") or 0)
        duration_unit = DEFAULT_DURATION_UNIT
    duration_value, duration_unit = normalize_duration(duration_value, duration_unit)
    if duration_value <= 0:
        return False
    plan = db.get_plan(int(key["plan_id"])) if key.get("plan_id") else None
    device_limit, _, _, plan_limit_type = _plan_limits(plan)
    traffic_mode = key.get("traffic_mode")
    if traffic_mode not in {"periodic", "total", "fixed"}:
        traffic_mode = "fixed"
    quota = max(0, int(key.get("traffic_quota_gb") or 0))
    if traffic_mode == "total" and plan:
        traffic_limit_gb = pricing.effective_traffic_limit_gb(
            plan, duration_value, duration_unit
        )
    else:
        traffic_limit_gb = quota or int(key.get("traffic_limit_gb") or 0)
    key_limit_type = key.get("device_limit_type")
    device_limit_type = (
        key_limit_type if key_limit_type in {"ip", "hwid"} else plan_limit_type
    )
    now = _now()
    new_expiry = add_duration(now, duration_value, duration_unit)
    try:
        xui.upsert_client(
            host,
            email=key["email"],
            expiry_ms=int(new_expiry.timestamp() * 1000),
            client_uuid=key.get("client_uuid") or "",
            sub_token=key.get("sub_token") or "",
            device_limit=device_limit or int(key.get("device_limit") or 0),
            device_limit_type=device_limit_type,
            traffic_limit_gb=traffic_limit_gb,
        )
    except xui.PanelError as exc:
        logger.warning("Не удалось активировать подписку %s: %s", key.get("id"), exc)
        return False
    db.update_key(
        int(key["id"]),
        expiry_at=new_expiry.isoformat(timespec="seconds"),
        pending_activation=0,
        pending_months=0,
        pending_duration_value=0,
        pending_duration_unit=DEFAULT_DURATION_UNIT,
        started_at=now.isoformat(timespec="seconds"),
        traffic_limit_gb=traffic_limit_gb,
        traffic_period_started_at=(
            now.isoformat(timespec="seconds") if traffic_mode == "periodic" else None
        ),
    )
    logger.info("Подписка %s активирована после первого подключения", key.get("id"))
    return True


def activate_pending_keys() -> int:
    activated = 0
    for key in db.pending_keys():
        try:
            if activate_pending_key(key):
                activated += 1
        except Exception:  # noqa: BLE001 - фоновый воркер не должен падать
            logger.exception("Ошибка активации подписки %s", key.get("id"))
    return activated


def start_activation_worker(interval: int = 60) -> None:
    """Запускает фоновую проверку подключений отложенных подписок."""
    global _worker_started
    if _worker_started:
        return
    _worker_started = True

    def loop() -> None:
        while True:
            try:
                activate_pending_keys()
            except Exception:  # noqa: BLE001
                logger.exception("Ошибка фоновой активации подписок")
            time.sleep(max(15, int(interval)))

    threading.Thread(target=loop, name="pending-activation", daemon=True).start()
