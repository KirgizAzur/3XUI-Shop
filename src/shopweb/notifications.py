"""Уведомления администраторов через Telegram-бота магазина."""

from __future__ import annotations

import html
import ipaddress
import logging
import re
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests

from . import config, db, email_service

logger = logging.getLogger(__name__)
API_URL = "https://api.telegram.org/bot{token}/sendMessage"


def _format_amount(value: object) -> str:
    try:
        return f"{float(value):g} ₽"
    except (TypeError, ValueError):
        return "—"


def _admin_chat_ids(settings: dict[str, str]) -> list[str]:
    admin_id = (settings.get("telegram_admin_user_id") or "").strip()
    if admin_id.isdigit():
        user = db.get_user(int(admin_id))
        if (
            user
            and user.get("is_admin")
            and not user.get("is_banned")
            and user.get("telegram_id")
        ):
            return [str(user["telegram_id"])]
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT telegram_id FROM users "
            "WHERE is_admin = 1 AND is_banned = 0 AND telegram_id IS NOT NULL"
        ).fetchall()
    return [str(row["telegram_id"]) for row in rows if row["telegram_id"]]


def _post(chat_id: str, text: str) -> bool:
    token = (db.get_setting("telegram_bot_token") or "").strip()
    if not token:
        return False
    try:
        response = requests.post(
            API_URL.format(token=token),
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=8,
        )
        if response.status_code >= 400:
            logger.warning("Telegram-сообщение не отправлено (%s): %s", chat_id, response.text[:200])
            return False
        return True
    except requests.RequestException as exc:
        logger.warning("Ошибка Telegram-сообщения: %s", exc)
        return False


def _send(chat_id: str, text: str) -> None:
    settings = db.get_settings()
    if settings.get("telegram_notifications_enabled") != "1":
        return
    _post(chat_id, text)


def send_admin_document(path: str, filename: str, caption: str) -> int:
    """Отправляет файл администраторам в Telegram. Возвращает число доставок."""
    settings = db.get_settings()
    if settings.get("telegram_notifications_enabled") != "1":
        return 0
    token = (settings.get("telegram_bot_token") or "").strip()
    if not token:
        return 0
    sent = 0
    for chat_id in _admin_chat_ids(settings):
        try:
            with open(path, "rb") as handle:
                response = requests.post(
                    f"https://api.telegram.org/bot{token}/sendDocument",
                    data={
                        "chat_id": chat_id,
                        "caption": caption,
                        "parse_mode": "HTML",
                    },
                    files={"document": (filename, handle, "application/zip")},
                    timeout=60,
                )
            if response.status_code < 400:
                sent += 1
            else:
                logger.warning(
                    "Telegram-бэкап не отправлен (%s): %s",
                    chat_id,
                    response.text[:200],
                )
        except (OSError, requests.RequestException) as exc:
            logger.warning("Ошибка отправки Telegram-бэкапа: %s", exc)
    return sent


def notify_async(text: str) -> None:
    """Отправляет уведомление администраторам в фоне, не задерживая запрос."""
    settings = db.get_settings()
    if settings.get("telegram_notifications_enabled") != "1":
        return
    if not (settings.get("telegram_bot_token") or "").strip():
        return
    chat_ids = _admin_chat_ids(settings)
    if not chat_ids:
        return
    threading.Thread(
        target=lambda: [_send(chat_id, text) for chat_id in chat_ids],
        name="telegram-notify",
        daemon=True,
    ).start()


def notify_new_user(user: dict, *, first_admin: bool = False) -> None:
    username = user.get("username") or "—"
    email = user.get("email") or "—"
    referrer = ""
    if user.get("referred_by"):
        parent = db.get_user(int(user["referred_by"]))
        if parent:
            referrer = parent.get("username") or parent.get("email") or str(parent["id"])
    lines = [
        "🆕 <b>Новый пользователь</b>",
        f"Логин: <b>{html.escape(str(username))}</b>",
        f"E-mail: <code>{html.escape(str(email))}</code>",
    ]
    if referrer:
        lines.append(f"Пригласил: <b>{html.escape(str(referrer))}</b>")
    if first_admin:
        lines.append("👑 Первый пользователь — администратор")
    notify_async("\n".join(lines))


def notify_topup(order: dict) -> None:
    user = db.get_user(int(order["user_id"])) if order.get("user_id") else None
    who = (user.get("username") or user.get("email") or "—") if user else "—"
    lines = [
        "💰 <b>Пополнение баланса</b>",
        f"Пользователь: <b>{html.escape(str(who))}</b>",
        f"Сумма: <b>{_format_amount(order.get('total'))}</b>",
        f"Способ: {html.escape(str(order.get('payment_method') or '—'))}",
    ]
    if order.get("public_id"):
        lines.append(f"Заказ: <code>{html.escape(str(order['public_id']))}</code>")
    notify_async("\n".join(lines))


def notify_purchase(order: dict) -> None:
    user = db.get_user(int(order["user_id"])) if order.get("user_id") else None
    who = (user.get("username") or user.get("email") or "—") if user else "—"
    plan = order.get("plan_name") or "тариф"
    lines = [
        "✅ <b>Покупка подписки</b>",
        f"Пользователь: <b>{html.escape(str(who))}</b>",
        f"Тариф: <b>{html.escape(str(plan))}</b>",
        f"Сумма: <b>{_format_amount(order.get('total'))}</b>",
        f"Способ: {html.escape(str(order.get('payment_method') or '—'))}",
    ]
    if order.get("public_id"):
        lines.append(f"Заказ: <code>{html.escape(str(order['public_id']))}</code>")
    notify_async("\n".join(lines))


def notify_trial(order: dict) -> None:
    user = db.get_user(int(order["user_id"])) if order.get("user_id") else None
    who = (user.get("username") or user.get("email") or "—") if user else "—"
    lines = [
        "🎁 <b>Выдан пробный период</b>",
        f"Пользователь: <b>{html.escape(str(who))}</b>",
        f"Сервер: <b>{html.escape(str(order.get('host_name') or '—'))}</b>",
    ]
    if order.get("public_id"):
        lines.append(f"Заказ: <code>{html.escape(str(order['public_id']))}</code>")
    notify_async("\n".join(lines))


def notify_admin_problem(
    kind: str,
    title: str,
    details: str,
    *,
    dedupe_key: str = "",
    cooldown_seconds: int = 1800,
    link_path: str = "",
) -> bool:
    """Отправляет администраторам уведомление о проблеме с защитой от спама."""
    settings = db.get_settings()
    if settings.get("telegram_notifications_enabled") != "1":
        return False
    if not (settings.get("telegram_bot_token") or "").strip():
        return False
    if not _admin_chat_ids(settings):
        return False
    key = dedupe_key or f"{kind}:{title}"
    if not db.claim_admin_alert(
        kind, title, details, key, cooldown_seconds=cooldown_seconds
    ):
        return False
    text = f"🚨 <b>{html.escape(title)}</b>\n{html.escape(details)}"
    public = (config.PUBLIC_URL or "").rstrip("/")
    if public and link_path:
        text += f'\n\n<a href="{html.escape(public + link_path)}">Открыть в админке</a>'
    notify_async(text)
    return True


def _ticket_who(ticket: dict) -> str:
    return str(
        ticket.get("user_username")
        or ticket.get("user_email")
        or f"#{ticket.get('user_id') or '—'}"
    )


def _ticket_excerpt(value: object, limit: int = 400) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _public_link(path: str) -> str:
    public = (config.PUBLIC_URL or "").rstrip("/")
    return f"{public}{path}" if public else ""


def notify_support_new(ticket: dict, body: str) -> None:
    """Уведомляет администраторов о новом обращении в поддержку."""
    lines = [
        "🆘 <b>Новое обращение в поддержку</b>",
        f"Пользователь: <b>{html.escape(_ticket_who(ticket))}</b>",
        f"Тема: <b>{html.escape(str(ticket.get('subject') or '—'))}</b>",
        f"Сообщение: {html.escape(_ticket_excerpt(body))}",
    ]
    link = _public_link(f"/admin/tickets/{int(ticket.get('id') or 0)}")
    if link:
        lines.append(f'\n<a href="{html.escape(link)}">Открыть обращение в админке</a>')
    notify_async("\n".join(lines))


def notify_support_user_reply(ticket: dict, body: str) -> None:
    """Уведомляет администраторов о новом сообщении пользователя в обращении."""
    lines = [
        "💬 <b>Новое сообщение в обращении</b>",
        f"Пользователь: <b>{html.escape(_ticket_who(ticket))}</b>",
        f"Тема: <b>{html.escape(str(ticket.get('subject') or '—'))}</b>",
        f"Сообщение: {html.escape(_ticket_excerpt(body))}",
    ]
    link = _public_link(f"/admin/tickets/{int(ticket.get('id') or 0)}")
    if link:
        lines.append(f'\n<a href="{html.escape(link)}">Открыть обращение в админке</a>')
    notify_async("\n".join(lines))


def _send_support_reply(ticket: dict, body: str) -> None:
    user_id = int(ticket.get("user_id") or 0)
    user = db.get_user(user_id) if user_id else None
    if not user:
        logger.warning("Поддержка: пользователь обращения #%s не найден", ticket.get("id"))
        return
    subject = str(ticket.get("subject") or "Обращение в поддержку")
    link = _public_link(f"/account/support/{int(ticket.get('id') or 0)}")
    lines = [
        "💬 <b>Ответ поддержки</b>",
        f"Тема: <b>{html.escape(subject)}</b>",
        f"Сообщение: {html.escape(_ticket_excerpt(body, 1000))}",
    ]
    if link:
        lines.append(f'\n<a href="{html.escape(link)}">Открыть обращение</a>')
    sent = False
    chat_id = str(user.get("telegram_id") or "").strip()
    if chat_id:
        sent = _post(chat_id, "\n".join(lines))
    if not sent:
        email = str(user.get("email") or "").strip()
        if email and not email.lower().endswith("@telegram.local"):
            sent = email_service.send_support_reply(email, subject, body, link)
    if not sent:
        logger.warning(
            "Поддержка: не удалось уведомить пользователя #%s по обращению #%s",
            user_id,
            ticket.get("id"),
        )


def notify_support_reply(ticket: dict, body: str) -> None:
    """Уведомляет автора обращения об ответе поддержки в фоне."""
    threading.Thread(
        target=_send_support_reply,
        args=(ticket, body),
        name="support-reply-notify",
        daemon=True,
    ).start()


def notify_telegram_unlink_code(user: dict, code: str) -> bool:
    """Отправляет в Telegram код подтверждения отвязки аккаунта."""
    chat_id = str(user.get("telegram_id") or "").strip()
    if not chat_id:
        return False
    text = (
        "🔐 <b>Подтверждение отвязки Telegram</b>\n"
        f"Код: <code>{html.escape(code)}</code>\n\n"
        "Введите его на сайте в течение 10 минут. "
        "Если это были не вы — не сообщайте код никому."
    )
    return _post(chat_id, text)


def _login_os_label(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    match = re.search(r"android\s+([0-9]+(?:\.[0-9]+)?)", ua)
    if match:
        return f"Android {match.group(1)}"
    match = re.search(r"(?:iphone os|cpu os)\s+([0-9]+(?:[._][0-9]+)?)", ua)
    if match:
        return f"iOS {match.group(1).replace('_', '.')}"
    if "windows" in ua:
        return "Windows"
    if "macintosh" in ua or "mac os x" in ua:
        return "macOS"
    if "linux" in ua:
        return "Linux"
    return ""


def _login_device_label(user_agent: str, device_hint: str = "") -> str:
    """Понятная подпись приложения/браузера и ОС вместо голого User-Agent."""
    ua = (user_agent or "").strip()
    low = ua.lower()
    os_name = _login_os_label(ua)
    suffix = f" ({os_name})" if os_name else ""
    if device_hint == "telegram_mini_app":
        return f"Telegram{suffix}" if os_name else "Telegram"
    if not ua:
        return "Неизвестное устройство"
    if "telegram-android" in low or ("telegram" in low and "android" in low):
        app = "Telegram"
    elif "telegram-ios" in low or (
        "telegram" in low and ("iphone" in low or "ipad" in low)
    ):
        app = "Telegram"
    elif (
        "telegramdesktop" in low
        or "telegram-desktop" in low
        or "telegram desktop" in low
    ):
        app = "Telegram Desktop"
    elif "telegram" in low:
        app = "Telegram"
    elif "yabrowser" in low or "yaapp_" in low or "yandex" in low:
        app = "Yandex Browser"
    elif "edg/" in low or "edga/" in low or "edgios/" in low:
        app = "Microsoft Edge"
    elif "opr/" in low or "opera" in low:
        app = "Opera"
    elif "firefox/" in low or "fxios/" in low:
        app = "Firefox"
    elif "crios/" in low or "chrome/" in low or "chromium/" in low:
        app = "Chrome"
    elif "safari/" in low:
        app = "Safari"
    elif "okhttp" in low:
        app = "Мобильное приложение"
    else:
        return "Неизвестное устройство"
    return f"{app}{suffix}"


def _login_ip_label(ip: str) -> str:
    value = (ip or "").strip()
    if not value:
        return "—"
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return value
    if address.is_private or address.is_loopback:
        return f"{value} (локальный шлюз / VPN)"
    return value


def notify_login(
    user: dict,
    ip: str,
    user_agent: str,
    device_hint: str = "",
) -> None:
    """Сообщает пользователю в Telegram о новом входе в аккаунт."""
    chat_id = str(user.get("telegram_id") or "").strip()
    if not chat_id:
        return
    device = _login_device_label(user_agent, device_hint)
    try:
        tz = ZoneInfo(db.get_setting("timezone") or "UTC")
    except Exception:
        tz = timezone.utc
    moment = datetime.now(timezone.utc).astimezone(tz).strftime("%d.%m.%Y %H:%M")
    who = user.get("username") or user.get("email") or "аккаунт"
    text = (
        "🔐 <b>Вход в аккаунт</b>\n"
        f"Аккаунт: <b>{html.escape(str(who))}</b>\n"
        f"Время: {moment}\n"
        f"IP: <code>{html.escape(_login_ip_label(ip))}</code>\n"
        f"Приложение / браузер: {html.escape(device)}\n\n"
        "Если это были не вы — смените пароль в профиле."
    )
    threading.Thread(
        target=lambda: _post(chat_id, text),
        name="telegram-login-notify",
        daemon=True,
    ).start()


def notify_key_expiry(key: dict) -> bool:
    """Предупреждает пользователя в Telegram об окончании подписки."""
    chat_id = str(key.get("telegram_id") or "").strip()
    if not chat_id:
        return False
    host = key.get("host_name") or "сервер"
    plan = key.get("plan_name") or "тариф"
    expires = key.get("time_left") or key.get("expiry_at") or "—"
    is_trial = bool(key.get("is_trial")) or str(key.get("title") or "") == "Пробный период"
    if is_trial:
        lines = [
            "⏳ <b>Пробный период заканчивается</b>",
            f"Сервер: <b>{html.escape(str(host))}</b>",
            f"Осталось: <b>{html.escape(str(expires))}</b>",
            "\nПродлить пробный период нельзя. Выберите подходящий тариф и оформите подписку.",
        ]
        public = (config.PUBLIC_URL or "").rstrip("/")
        if public:
            lines.append(f'\n<a href="{html.escape(public)}/tariffs">Выбрать тариф</a>')
        return _post(chat_id, "\n".join(lines))
    lines = [
        "⏰ <b>Подписка скоро закончится</b>",
        f"Сервер: <b>{html.escape(str(host))}</b>",
        f"Тариф: <b>{html.escape(str(plan))}</b>",
        f"Осталось: <b>{html.escape(str(expires))}</b>",
    ]
    public = (config.PUBLIC_URL or "").rstrip("/")
    if public:
        lines.append(
            f'\n<a href="{html.escape(public)}/account/subscriptions/{int(key["id"])}">'
            "Открыть подписку</a>"
        )
    return _post(chat_id, "\n".join(lines))
