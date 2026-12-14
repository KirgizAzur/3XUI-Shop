"""Telegram-бот магазина: кабинет пользователя, покупка и уведомления."""

from __future__ import annotations

import hmac
import html
import json
import logging
import secrets
import threading

import requests
from flask import Blueprint, jsonify, request

from . import auth, config, db, notifications, payments, provisioning
from .utils import build_subscription_url, fmt_money

logger = logging.getLogger(__name__)
bp = Blueprint("telegram_bot", __name__)
API = "https://api.telegram.org/bot{token}/{method}"
WEBHOOK_SALT = "3xui-shop-telegram-webhook"


def webhook_secret() -> str:
    stored = (db.get_setting("telegram_webhook_secret") or "").strip()
    if len(stored) >= 32:
        return stored
    secret = secrets.token_hex(32)
    db.set_setting("telegram_webhook_secret", secret)
    return secret


def _settings() -> dict[str, str]:
    return db.get_settings()


def _token() -> str:
    return (db.get_setting("telegram_bot_token") or "").strip()


def _public_url() -> str:
    return (config.PUBLIC_URL or "").rstrip("/")


def _api(method: str, payload: dict) -> dict:
    token = _token()
    if not token:
        return {}
    try:
        response = requests.post(
            API.format(token=token, method=method),
            json=payload,
            timeout=12,
        )
        if response.status_code >= 400:
            logger.warning("Telegram API %s: %s", method, response.text[:200])
            return {}
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Telegram API %s недоступен: %s", method, exc)
        return {}


def send_message(chat_id: int | str, text: str, keyboard: dict | None = None) -> None:
    payload: dict = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if keyboard:
        payload["reply_markup"] = keyboard
    _api("sendMessage", payload)


def answer_callback(callback_id: str, text: str = "") -> None:
    _api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})


def _button(text: str, callback: str) -> dict:
    return {"text": text[:60], "callback_data": callback[:64]}


def _url_button(text: str, url: str) -> dict:
    return {"text": text[:60], "url": url}


def _keyboard(rows: list[list[dict]]) -> dict:
    return {"inline_keyboard": rows}


def _site_url(path: str = "") -> str:
    base = _public_url()
    if not base:
        return ""
    return base + (path if path.startswith("/") else "/" + path)


def _user_label(user: dict) -> str:
    return user.get("username") or user.get("email") or f"#{user.get('id')}"


def _is_admin(user: dict) -> bool:
    if not user or not user.get("is_admin"):
        return False
    selected = (db.get_setting("telegram_admin_user_id") or "").strip()
    return not selected.isdigit() or int(selected) == int(user["id"])


def _menu_keyboard(user: dict) -> dict:
    rows = [
        [_button("👤 Профиль", "profile"), _button("📦 Подписки", "subscriptions")],
        [_button("🛒 Тарифы", "plans")],
    ]
    if _is_admin(user):
        rows.append([_button("🛠 Админ-панель", "admin")])
    return _keyboard(rows)


def _send_app_button(chat_id: int | str, user: dict) -> None:
    url = _site_url("/telegram-app")
    if not url.startswith("https://"):
        _send_menu(chat_id, user)
        return
    keyboard = {
        "inline_keyboard": [
            [{"text": "🚀 Открыть кабинет", "web_app": {"url": url}}],
            [{"text": "🌐 Открыть на сайте", "url": _site_url("/account/")}],
        ]
    }
    send_message(
        chat_id,
        f"Привет, <b>{html.escape(_user_label(user))}</b>!\n"
        "Открой кабинет кнопкой ниже — профиль, подписки и тарифы в одном окне.",
        keyboard,
    )


def _send_menu(chat_id: int | str, user: dict, text: str | None = None) -> None:
    send_message(
        chat_id,
        text or f"Привет, <b>{html.escape(_user_label(user))}</b>! Выбери раздел:",
        _menu_keyboard(user),
    )


def ensure_webhook() -> None:
    """Регистрирует webhook у Telegram, если задан публичный URL и токен."""
    public = _public_url()
    token = _token()
    if not public or not token:
        return
    url = f"{public}/telegram/webhook/{webhook_secret()}"
    try:
        response = requests.post(
            API.format(token=token, method="setWebhook"),
            data={
                "url": url,
                "allowed_updates": json.dumps(["message", "callback_query"]),
                "secret_token": webhook_secret(),
            },
            timeout=12,
        )
        if response.status_code >= 400:
            logger.warning("Не удалось установить webhook Telegram: %s", response.text[:200])
    except requests.RequestException as exc:
        logger.warning("Не удалось установить webhook Telegram: %s", exc)


def ensure_webhook_async() -> None:
    if not _token() or not _public_url():
        return
    threading.Thread(target=ensure_webhook, name="telegram-webhook", daemon=True).start()


def _site_user(tg_user: dict) -> dict | None:
    telegram_id = int(tg_user.get("id") or 0)
    user = db.get_user_by_telegram_id(telegram_id) if telegram_id else None
    if user:
        return user
    if db.get_setting("registration_enabled", "1") != "1":
        return None
    desired = (tg_user.get("username") or f"tg{telegram_id}").strip()
    if len(desired) < 3:
        desired = f"tg{telegram_id}"
    name = " ".join(
        part for part in (tg_user.get("first_name"), tg_user.get("last_name")) if part
    ).strip() or desired
    user, _first_admin = db.create_user(
        email=f"tg{telegram_id}@telegram.local",
        password_hash=auth.hash_password(secrets.token_urlsafe(24)),
        name=name,
        username=desired[:32],
        telegram_id=telegram_id,
        telegram_username=(tg_user.get("username") or "")[:64],
        has_password=0,
    )
    if user:
        notifications.notify_new_user(user)
    return user


def _profile(chat_id: int | str, user: dict) -> None:
    lines = [
        "👤 <b>Профиль</b>",
        f"Логин: <b>{html.escape(_user_label(user))}</b>",
        f"E-mail: <code>{html.escape(str(user.get('email') or '—'))}</code>",
        f"Баланс: <b>{fmt_money(user.get('balance') or 0)}</b>",
    ]
    if user.get("referral_code"):
        lines.append(f"Реферальный код: <code>{html.escape(str(user['referral_code']))}</code>")
    rows = []
    if _site_url("/account/profile"):
        rows.append([_url_button("⚙️ Настройки на сайте", _site_url("/account/profile"))])
    send_message(chat_id, "\n".join(lines), _keyboard(rows))


def _subscriptions(chat_id: int | str, user: dict) -> None:
    keys = db.user_keys(int(user["id"]))
    lines = ["📦 <b>Мои подписки</b>"]
    rows: list[list[dict]] = []
    if not keys:
        lines.append("У тебя пока нет подписок.")
    for index, key in enumerate(keys[:8], 1):
        status = "активна" if key.get("is_active") else "неактивна"
        expires = key.get("time_left") or key.get("expiry_at") or "—"
        lines.append(
            f"\n{index}. <b>{html.escape(str(key.get('host_name') or 'Сервер'))}</b> — {status}\n"
            f"Осталось: {html.escape(str(expires))}"
        )
        host = {"subscription_base": key.get("subscription_base") or ""}
        url = build_subscription_url(
            host, key.get("sub_token") or "", key.get("client_uuid") or ""
        )
        if url:
            rows.append([_url_button(f"🔗 Подписка {index}", url)])
    if _site_url("/account/subscriptions"):
        rows.append([_url_button("📱 Все подписки на сайте", _site_url("/account/subscriptions"))])
    send_message(chat_id, "\n".join(lines), _keyboard(rows))


def _plans(chat_id: int | str) -> None:
    groups = db.plans_by_host(active_only=True)
    lines = ["🛒 <b>Тарифы</b>\nВыбери подходящий:"]
    rows: list[list[dict]] = []
    for group in groups[:8]:
        for plan in group["plans"][:6]:
            label = f"{group['host_name']} · {plan['name']} · {fmt_money(plan['price'])}"
            rows.append([_button(label, f"plan:{plan['id']}")])
    if not rows:
        lines.append("Сейчас нет доступных тарифов.")
    if _site_url("/tariffs"):
        rows.append([_url_button("🌐 Открыть тарифы на сайте", _site_url("/tariffs"))])
    send_message(chat_id, "\n".join(lines), _keyboard(rows))


def _plan_details(chat_id: int | str, user: dict, plan_id: int) -> None:
    plan = db.get_plan(plan_id)
    if not plan or not plan.get("is_active"):
        send_message(chat_id, "Тариф недоступен.")
        return
    host = db.get_host(int(plan["host_id"]))
    if not host or not host.get("is_active"):
        send_message(chat_id, "Сервер тарифа временно недоступен.")
        return
    settings = _settings()
    methods = payments.available_methods(settings, user)
    lines = [
        f"📄 <b>{html.escape(str(plan['name']))}</b>",
        f"Сервер: <b>{html.escape(str(host['name']))}</b>",
        f"Цена: <b>{fmt_money(plan['price'])}</b>",
        f"Срок: {html.escape(str(plan.get('duration_value') or plan.get('months')))}"
        f" {html.escape({'day': 'дн.', 'month': 'мес.', 'year': 'г.', 'hour': 'ч.'}.get(str(plan.get('duration_unit') or 'month'), 'мес.'))}",
    ]
    if plan.get("device_limit"):
        lines.append(f"Устройств: до {plan['device_limit']}")
    if plan.get("traffic_limit_gb"):
        lines.append(f"Трафик: {plan['traffic_limit_gb']} ГБ")
    rows = []
    for method in methods:
        if method["id"] in {"balance", "yookassa", "cryptobot", "heleket", "platega", "manual"}:
            rows.append(
                [_button(f"Оплатить: {method['name']}", f"buy:{method['id']}:{plan['id']}")]
            )
    rows.append([_button("⬅️ Назад к тарифам", "plans")])
    send_message(chat_id, "\n".join(lines), _keyboard(rows))


def _purchase(chat_id: int | str, user: dict, method: str, plan_id: int) -> None:
    plan = db.get_plan(plan_id)
    if not plan or not plan.get("is_active"):
        send_message(chat_id, "Тариф недоступен.")
        return
    host = db.get_host(int(plan["host_id"]))
    if not host or not host.get("is_active"):
        send_message(chat_id, "Сервер тарифа временно недоступен.")
        return
    total = float(plan.get("price") or 0)
    if total < 0:
        send_message(chat_id, "Некорректная цена тарифа.")
        return
    duration_value = int(plan.get("duration_value") or plan.get("months") or 1)
    duration_unit = plan.get("duration_unit") or "month"
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=total,
        discount=0,
        total=total,
        plan_id=int(plan["id"]),
        host_id=int(plan["host_id"]),
        months=int(plan.get("months") or 0),
        duration_value=duration_value,
        duration_unit=duration_unit,
        email=user.get("email") or "",
        payment_method=method,
        status="created",
    )
    if not order:
        send_message(chat_id, "Не удалось создать заказ. Попробуй позже.")
        return
    if method == "balance":
        fresh = db.get_user(int(user["id"])) or user
        if float(fresh.get("balance") or 0) < total:
            db.cancel_order(int(order["id"]))
            send_message(chat_id, "На балансе недостаточно средств. Пополни баланс на сайте.")
            return
        new_balance = db.adjust_balance(int(user["id"]), -total)
        if new_balance is None:
            db.cancel_order(int(order["id"]))
            send_message(chat_id, "Не удалось списать средства с баланса.")
            return
        db.mark_order_paid(
            int(order["id"]), payment_id=f"balance:{order['public_id']}", method="balance"
        )
        result = provisioning.fulfill_order(int(order["id"]), method="balance")
        if not result.get("ok"):
            db.adjust_balance(int(user["id"]), total)
            db.fail_order(int(order["id"]), result.get("error") or "Ошибка выдачи")
            send_message(chat_id, f"Не удалось выдать подписку: {html.escape(str(result.get('error') or 'ошибка'))}")
            return
        send_message(
            chat_id,
            "✅ <b>Подписка готова!</b>\n"
            f"Тариф: <b>{html.escape(str(plan['name']))}</b>\n"
            "Посмотреть ссылку можно в разделе «Подписки».",
            _keyboard([[_button("📦 Мои подписки", "subscriptions")]]),
        )
        return

    settings = _settings()
    try:
        result = payments.create_payment(order, method, settings, _public_url())
    except payments.PaymentError as exc:
        db.cancel_order(int(order["id"]))
        send_message(chat_id, f"Не удалось создать платёж: {html.escape(str(exc))}")
        return
    payment_url = (result.get("payment_url") or "").strip()
    if payment_url.startswith("/"):
        payment_url = _site_url(payment_url)
    if not payment_url:
        send_message(chat_id, "Платёж создан, но ссылка на оплату недоступна. Проверь заказ на сайте.")
        return
    send_message(
        chat_id,
        "💳 <b>Счёт создан</b>\n"
        f"Тариф: <b>{html.escape(str(plan['name']))}</b>\n"
        f"К оплате: <b>{fmt_money(total)}</b>\n\n"
        "После оплаты подписка появится в разделе «Подписки».",
        _keyboard([
            [_url_button("Перейти к оплате", payment_url)],
            [_button("📦 Мои подписки", "subscriptions")],
        ]),
    )


def _admin_menu(chat_id: int | str, user: dict) -> None:
    if not _is_admin(user):
        send_message(chat_id, "Нет доступа к админ-панели.")
        return
    stats = db.admin_stats()
    text = (
        "🛠 <b>Админ-панель</b>\n\n"
        f"Пользователей: <b>{stats['users']}</b>\n"
        f"Подписок: <b>{stats['keys']}</b>\n"
        f"Заказов: <b>{stats['orders']}</b>\n"
        f"Поступления: <b>{fmt_money(stats['revenue'])}</b>"
    )
    rows = [
        [_button("👥 Пользователи", "admin:users")],
        [_url_button("🌐 Открыть веб-админку", _site_url("/admin/"))] if _site_url("/admin/") else [],
    ]
    send_message(chat_id, text, _keyboard([row for row in rows if row]))


def _admin_users(chat_id: int | str, user: dict) -> None:
    if not _is_admin(user):
        return
    users, _total = db.list_users(per_page=12)
    rows = []
    for item in users:
        label = f"{item.get('username') or item.get('email')} · {fmt_money(item.get('balance') or 0)}"
        rows.append([_button(label, f"admin:user:{item['id']}")])
    rows.append([_button("⬅️ Назад", "admin")])
    send_message(chat_id, "👥 <b>Пользователи</b>\nВыбери пользователя:", _keyboard(rows))


def _admin_user(chat_id: int | str, user: dict, target_id: int) -> None:
    if not _is_admin(user):
        return
    target = db.get_user(target_id)
    if not target:
        send_message(chat_id, "Пользователь не найден.")
        return
    keys = db.user_keys(target_id)
    text = (
        f"👤 <b>{html.escape(_user_label(target))}</b>\n"
        f"ID: <code>{target['id']}</code>\n"
        f"E-mail: <code>{html.escape(str(target.get('email') or '—'))}</code>\n"
        f"Баланс: <b>{fmt_money(target.get('balance') or 0)}</b>\n"
        f"Подписок: <b>{len(keys)}</b>"
    )
    rows = []
    if _site_url(f"/admin/users/{target_id}"):
        rows.append([_url_button("⚙️ Открыть в админке", _site_url(f"/admin/users/{target_id}"))])
    rows.append([_button("+100 ₽", f"admin:bonus:{target_id}:100")])
    rows.append([_button("+500 ₽", f"admin:bonus:{target_id}:500")])
    rows.append([_button("⬅️ К пользователям", "admin:users")])
    send_message(chat_id, text, _keyboard(rows))


def _admin_bonus(chat_id: int | str, user: dict, target_id: int, amount: float) -> None:
    if not _is_admin(user):
        return
    target = db.get_user(target_id)
    if not target:
        send_message(chat_id, "Пользователь не найден.")
        return
    new_balance = db.adjust_balance(target_id, amount)
    if new_balance is None:
        send_message(chat_id, "Не удалось изменить баланс.")
        return
    db.record_transaction(
        payment_id=f"adj:{secrets.token_hex(8)}",
        user_id=target_id,
        order_id=None,
        kind="adjustment",
        amount=amount,
        method="admin",
        meta=f"Telegram: {_user_label(user)}",
    )
    send_message(
        chat_id,
        f"✅ Начислено <b>{fmt_money(amount)}</b> пользователю "
        f"<b>{html.escape(_user_label(target))}</b>.\n"
        f"Новый баланс: <b>{fmt_money(new_balance)}</b>.",
    )


def _handle_message(message: dict) -> None:
    chat_id = int((message.get("chat") or {}).get("id") or 0)
    tg_user = message.get("from") or {}
    if not chat_id:
        return
    user = _site_user(tg_user)
    if not user:
        send_message(chat_id, "Регистрация через бота сейчас закрыта. Зарегистрируйся на сайте.")
        return
    if user.get("is_banned"):
        send_message(chat_id, "Аккаунт заблокирован. Обратитесь в поддержку.")
        return
    _send_app_button(chat_id, user)


def _handle_callback(callback: dict) -> None:
    callback_id = str(callback.get("id") or "")
    answer_callback(callback_id)
    message = callback.get("message") or {}
    chat_id = int((message.get("chat") or {}).get("id") or 0)
    tg_user = callback.get("from") or {}
    if not chat_id:
        return
    user = _site_user(tg_user)
    if not user:
        send_message(chat_id, "Аккаунт не найден.")
        return
    if user.get("is_banned"):
        send_message(chat_id, "Аккаунт заблокирован. Обратитесь в поддержку.")
        return
    data = str(callback.get("data") or "")
    parts = data.split(":")
    action = parts[0]
    if action == "profile":
        _profile(chat_id, user)
    elif action == "subscriptions":
        _subscriptions(chat_id, user)
    elif action == "plans":
        _plans(chat_id)
    elif action == "plan" and len(parts) >= 2:
        try:
            _plan_details(chat_id, user, int(parts[1]))
        except ValueError:
            _plans(chat_id)
    elif action == "buy" and len(parts) >= 3:
        try:
            _purchase(chat_id, user, parts[1], int(parts[2]))
        except ValueError:
            _plans(chat_id)
    elif data == "admin":
        _admin_menu(chat_id, user)
    elif data == "admin:users":
        _admin_users(chat_id, user)
    elif data.startswith("admin:user:") and len(parts) >= 3:
        _admin_user(chat_id, user, int(parts[2]))
    elif data.startswith("admin:bonus:") and len(parts) >= 4:
        _admin_bonus(chat_id, user, int(parts[2]), float(parts[3]))
    else:
        _send_menu(chat_id, user)


def _handle_update(update: dict) -> None:
    try:
        if "message" in update:
            _handle_message(update["message"] or {})
        elif "callback_query" in update:
            _handle_callback(update["callback_query"] or {})
    except Exception:
        logger.exception("Ошибка обработки Telegram update")


@bp.post("/telegram/webhook/<secret>")
def webhook(secret: str):
    if not hmac.compare_digest(secret, webhook_secret()):
        return jsonify(ok=False), 404
    header_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(header_secret, webhook_secret()):
        return jsonify(ok=False), 403
    update = request.get_json(silent=True) or {}
    threading.Thread(
        target=_handle_update, args=(update,), name="telegram-update", daemon=True
    ).start()
    return jsonify(ok=True)
