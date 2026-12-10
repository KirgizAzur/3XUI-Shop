"""Мелкие утилиты: форматирование, даты, ссылки, валидация."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from . import db

MONTHS_RU = [
    "янв", "фев", "мар", "апр", "мая", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
]

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")


def valid_username(value: str) -> bool:
    return bool(USERNAME_RE.match((value or "").strip()))


def normalize_username(value: str) -> str:
    return (value or "").strip().lstrip("@")


def subscription_code(sub_token: str | None, key_id: int | None = None) -> str:
    token = (sub_token or "").strip()
    if len(token) >= 6:
        return f"KZ-{token[:6].upper()}"
    if key_id:
        return f"KZ-{int(key_id):06d}"
    return "KZ-000000"


def valid_email(value: str) -> bool:
    value = (value or "").strip()
    return bool(value) and len(value) <= 254 and bool(EMAIL_RE.match(value))


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        raw = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def fmt_dt(value: str | None, tz_name: str = "Europe/Moscow", with_time: bool = True) -> str:
    dt = parse_dt(value)
    if not dt:
        return "—"
    try:
        tz = ZoneInfo(tz_name or "Europe/Moscow")
    except Exception:
        tz = timezone.utc
    local = dt.astimezone(tz)
    base = f"{local.day:02d} {MONTHS_RU[local.month - 1]} {local.year}"
    if with_time:
        base += f", {local:%H:%M}"
    return base


def fmt_date(value: str | None, tz_name: str = "Europe/Moscow") -> str:
    return fmt_dt(value, tz_name, with_time=False)


def fmt_money(value: Any, currency: str = "RUB") -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    if abs(amount - round(amount)) < 0.005:
        text = f"{amount:,.0f}".replace(",", " ")
    else:
        text = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    symbol = "₽" if (currency or "RUB").upper() == "RUB" else currency
    return f"{text} {symbol}"


def money_plain(value: Any) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    return f"{amount:.2f}".replace(",", ".")


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return few
    return many


def days_word(n: int) -> str:
    return f"{n} {plural(n, 'день', 'дня', 'дней')}"


def status_label(status: str) -> str:
    return db.ORDER_STATUS_LABELS.get(status, status)


def status_badge(status: str) -> str:
    return db.ORDER_STATUS_BADGES.get(status, "muted")


def status_title(status: str) -> str:
    return {
        "active": "Активна",
        "expired": "Истекла",
        "open": "Открыт",
        "answered": "Есть ответ",
        "closed": "Закрыт",
    }.get(status, status)


def mask_email(email: str) -> str:
    if not email or "@" not in email:
        return email or "—"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        return f"{local[0]}***@{domain}"
    return f"{local[0]}{'*' * min(4, len(local) - 2)}{local[-1]}@{domain}"


def safe_next(target: str | None, fallback: str = "/account") -> str:
    """Не даём использовать open redirect."""
    if not target:
        return fallback
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return fallback
    return target


def slugify(value: str, max_len: int = 24) -> str:
    value = (value or "").lower().strip()
    value = re.sub(r"[^a-z0-9._-]+", "-", value)
    value = value.strip("-._")
    return value[:max_len] or "user"


def origin_from_url(url: str) -> str:
    try:
        parsed = urlparse((url or "").strip())
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    except Exception:
        pass
    return ""


def build_subscription_url(host: dict[str, Any], sub_token: str, client_uuid: str = "") -> str:
    """Собирает ссылку подписки по настройкам хоста.

    Приоритет:
    1. subscription_base с плейсхолдером {token} или {uuid}.
    2. subscription_base + /<token>.
    3. origin панели + /sub/<token> (запасной вариант).
    """
    token = (sub_token or "").strip()
    uuid = (client_uuid or "").strip()
    base = (host.get("subscription_base") or "").strip().rstrip("/")
    if base:
        if "{token}" in base:
            return base.replace("{token}", token).replace("{uuid}", uuid)
        if "{uuid}" in base:
            return base.replace("{uuid}", uuid).replace("{token}", token)
        suffix = token or uuid
        return f"{base}/{suffix}" if suffix else base
    origin = origin_from_url(host.get("panel_url") or "")
    suffix = token or uuid
    if origin and suffix:
        return f"{origin}/sub/{suffix}"
    return ""


def parse_features(raw: str | None) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[\n;]+", raw)
    return [p.strip() for p in parts if p.strip()]


def plan_discount_percent(price: float, old_price: float | None) -> int:
    try:
        if old_price and float(old_price) > float(price) > 0:
            return round((1 - float(price) / float(old_price)) * 100)
    except (TypeError, ValueError):
        pass
    return 0


def relative_time(value: str | None, tz_name: str = "Europe/Moscow") -> str:
    dt = parse_dt(value)
    if not dt:
        return "—"
    delta = datetime.now(timezone.utc) - dt
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return "только что"
    if seconds < 3600:
        return f"{seconds // 60} мин назад"
    if seconds < 86400:
        return f"{seconds // 3600} ч назад"
    if seconds < 86400 * 7:
        return f"{seconds // 86400} дн назад"
    return fmt_date(value, tz_name)
