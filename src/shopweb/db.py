"""Слой хранения данных: SQLite, пользователи, тарифы, заказы, ключи.

Аккаунт создаётся по логину и e-mail; Telegram используется как
дополнительный способ входа. Первый зарегистрированный пользователь
становится администратором.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import BACKUP_DIR, DB_PATH
from .content_defaults import CONTENT_DEFAULTS
from .crypto import decrypt, encrypt
from .durations import DEFAULT_DURATION_UNIT, duration_to_months, normalize_duration

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Подключение и инициализация
# ---------------------------------------------------------------------------

def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _rows(cur: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(row) for row in cur.fetchall()]


def _one(cur: sqlite3.Cursor) -> dict[str, Any] | None:
    row = cur.fetchone()
    return dict(row) if row else None


SENSITIVE_SETTINGS = {
    "yookassa_secret_key",
    "cryptobot_token",
    "heleket_api_key",
    "platega_api_key",
    "telegram_bot_token",
    "smtp_password",
}

DEFAULT_SETTINGS: dict[str, str] = {
    # Бренд и сайт
    "brand_name": "3XUI Shop",
    "brand_subtitle": "VPN Shop",
    "site_title": "VPN-подписки с оплатой на сайте",
    "brand_tagline": "VPN без границ — быстро, приватно, надёжно",
    "brand_domain": "",
    "logo_image": "",
    "favicon_image": "",
    "support_email": "",
    "support_telegram": "",
    "announcement": "",
    "registration_enabled": "1",
    "maintenance_mode": "0",
    "theme": "dark",
    "theme_color": "blue",
    "timezone": "Europe/Moscow",
    "currency": "RUB",
    # Вход через Telegram
    "telegram_login_enabled": "0",
    "telegram_bot_token": "",
    "telegram_bot_username": "",
    "telegram_notifications_enabled": "1",
    "telegram_admin_user_id": "",
    "telegram_webhook_secret": "",
    # Автоматические бэкапы
    "backup_telegram_enabled": "0",
    "backup_interval_value": "1",
    "backup_interval_unit": "day",
    "backup_last_sent_at": "",
    # Пробный период
    "trial_enabled": "0",
    "trial_host_id": "",
    "trial_duration_value": "3",
    "trial_duration_unit": "day",
    "trial_traffic_gb": "10",
    "trial_device_limit": "1",
    "trial_device_limit_type": "ip",
    "trial_require_telegram": "0",
    # Почта для восстановления пароля (SMTP)
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
    "smtp_tls": "1",
    "smtp_ssl": "0",
    "reset_link_ttl_minutes": "60",
    # Платежи
    "balance_enabled": "1",
    "manual_enabled": "0",
    "manual_details": (
        "Переведите {amount} ₽ на карту 0000 0000 0000 0000.\n"
        "В комментарии укажите номер заказа: {order_id}.\n"
        "После оплаты нажмите «Я оплатил» — администратор подтвердит платёж."
    ),
    "yookassa_enabled": "0",
    "yookassa_shop_id": "",
    "yookassa_secret_key": "",
    "yookassa_receipts": "0",
    "cryptobot_enabled": "0",
    "cryptobot_token": "",
    "heleket_enabled": "0",
    "heleket_merchant_id": "",
    "heleket_api_key": "",
    "platega_enabled": "0",
    "platega_merchant_id": "",
    "platega_api_key": "",
    "usdt_rub_rate": "",
    # Рефералы
    "referrals_enabled": "1",
    "referral_percent": "10",
    "referral_tier1_count": "10",
    "referral_tier1_percent": "15",
    "referral_tier2_count": "20",
    "referral_tier2_percent": "20",
    "referral_tier3_count": "30",
    "referral_tier3_percent": "25",
    "referral_invitee_discount_enabled": "0",
    "referral_invitee_discount_percent": "10",
    "referral_invitee_tier1_count": "10",
    "referral_invitee_tier1_percent": "15",
    "referral_invitee_tier2_count": "20",
    "referral_invitee_tier2_percent": "20",
    "referral_invitee_tier3_count": "30",
    "referral_invitee_tier3_percent": "25",
    # Контент: значения по умолчанию для вкладки «Контент»
    **CONTENT_DEFAULTS,
}


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    email               TEXT NOT NULL UNIQUE COLLATE NOCASE,
    username            TEXT,
    password_hash       TEXT NOT NULL,
    name                TEXT,
    telegram_id         INTEGER,
    telegram_username   TEXT,
    notify_expiry       INTEGER NOT NULL DEFAULT 1,
    trial_used_at       TEXT,
    avatar_url          TEXT,
    has_password        INTEGER NOT NULL DEFAULT 1,
    email_verified      INTEGER NOT NULL DEFAULT 1,
    is_admin            INTEGER NOT NULL DEFAULT 0,
    is_banned           INTEGER NOT NULL DEFAULT 0,
    balance             REAL NOT NULL DEFAULT 0,
    referral_code       TEXT UNIQUE,
    referred_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    referral_balance    REAL NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    last_login_at       TEXT,
    password_changed_at TEXT
);

CREATE TABLE IF NOT EXISTS password_resets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_password_resets_user ON password_resets(user_id);

CREATE TABLE IF NOT EXISTS email_verifications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email       TEXT NOT NULL,
    purpose     TEXT NOT NULL DEFAULT 'register',
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT
    );
CREATE INDEX IF NOT EXISTS idx_email_verifications_user ON email_verifications(user_id);

CREATE TABLE IF NOT EXISTS pending_registrations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name          TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    ref_code      TEXT NOT NULL DEFAULT '',
    token_hash    TEXT NOT NULL UNIQUE,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    used_at       TEXT
    );
CREATE INDEX IF NOT EXISTS idx_pending_registrations_token ON pending_registrations(token_hash);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    ip          TEXT,
    user_agent  TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS hosts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    panel_url           TEXT NOT NULL,
    api_token           TEXT,
    inbound_ids         TEXT NOT NULL DEFAULT '',
    subscription_base   TEXT,
    server_label        TEXT,
    flag                TEXT DEFAULT '🌍',
    flow                TEXT DEFAULT '',
    verify_tls          INTEGER NOT NULL DEFAULT 0,
    is_active           INTEGER NOT NULL DEFAULT 1,
    sort_order          INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    host_id     INTEGER NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    months      INTEGER NOT NULL,
    duration_value INTEGER NOT NULL DEFAULT 1,
    duration_unit  TEXT NOT NULL DEFAULT 'month',
    price       REAL NOT NULL,
    old_price   REAL,
    features    TEXT,
    badge       TEXT,
    device_limit INTEGER NOT NULL DEFAULT 0,
    device_limit_type TEXT NOT NULL DEFAULT 'ip',
    traffic_limit_gb INTEGER NOT NULL DEFAULT 0,
    traffic_renewal_mode TEXT NOT NULL DEFAULT 'reset',
    traffic_mode TEXT NOT NULL DEFAULT 'total',
    start_on_first_use INTEGER NOT NULL DEFAULT 0,
    is_featured INTEGER NOT NULL DEFAULT 0,
    is_active   INTEGER NOT NULL DEFAULT 1,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plans_host ON plans(host_id);

CREATE TABLE IF NOT EXISTS vpn_keys (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    host_id     INTEGER NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    plan_id     INTEGER,
    client_uuid TEXT NOT NULL,
    sub_token   TEXT,
    email       TEXT NOT NULL UNIQUE,
    expiry_at   TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    comment     TEXT,
    title       TEXT,
    device_limit INTEGER NOT NULL DEFAULT 0,
    device_limit_type TEXT,
    traffic_limit_gb INTEGER NOT NULL DEFAULT 0,
    traffic_mode TEXT NOT NULL DEFAULT 'fixed',
    traffic_quota_gb INTEGER NOT NULL DEFAULT 0,
    traffic_period_days INTEGER NOT NULL DEFAULT 0,
    traffic_period_started_at TEXT,
    is_trial    INTEGER NOT NULL DEFAULT 0,
    auto_renew INTEGER NOT NULL DEFAULT 0,
    auto_renew_attempted_at TEXT,
    notified_expiry_at TEXT,
    pending_activation INTEGER NOT NULL DEFAULT 0,
    pending_months INTEGER NOT NULL DEFAULT 0,
    pending_duration_value INTEGER NOT NULL DEFAULT 0,
    pending_duration_unit TEXT NOT NULL DEFAULT 'month',
    renewal_lock_until TEXT,
    started_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_keys_user ON vpn_keys(user_id);
CREATE INDEX IF NOT EXISTS idx_keys_host ON vpn_keys(host_id);

CREATE TABLE IF NOT EXISTS host_inbound_meta (
    host_id       INTEGER NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    inbound_id    INTEGER NOT NULL,
    country_code  TEXT NOT NULL DEFAULT '',
    country_name  TEXT NOT NULL DEFAULT '',
    sort_order    INTEGER NOT NULL DEFAULT 0,
    is_visible    INTEGER NOT NULL DEFAULT 1,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (host_id, inbound_id)
);

CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id       TEXT NOT NULL UNIQUE,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL DEFAULT 'purchase',
    plan_id         INTEGER REFERENCES plans(id) ON DELETE SET NULL,
    host_id         INTEGER REFERENCES hosts(id) ON DELETE SET NULL,
    key_id          INTEGER REFERENCES vpn_keys(id) ON DELETE SET NULL,
    subscription_code TEXT NOT NULL DEFAULT '',
    months          INTEGER NOT NULL DEFAULT 0,
    duration_value  INTEGER NOT NULL DEFAULT 0,
    duration_unit   TEXT NOT NULL DEFAULT 'month',
    amount          REAL NOT NULL DEFAULT 0,
    discount        REAL NOT NULL DEFAULT 0,
    total           REAL NOT NULL DEFAULT 0,
    promo_code      TEXT,
    payment_method  TEXT,
    status          TEXT NOT NULL DEFAULT 'created',
    payment_id      TEXT,
    idempotency_key TEXT,
    payment_url     TEXT,
    payment_qr      TEXT,
    payment_token   TEXT,
    email           TEXT,
    error           TEXT,
    referral_paid   INTEGER NOT NULL DEFAULT 0,
    balance_credited INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    paid_at         TEXT,
    completed_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_payment ON orders(payment_id) WHERE payment_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);

CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    payment_id  TEXT NOT NULL UNIQUE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    order_id    INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    kind        TEXT NOT NULL DEFAULT 'purchase',
    amount      REAL NOT NULL,
    currency    TEXT NOT NULL DEFAULT 'RUB',
    method      TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'paid',
    meta        TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transactions_user ON transactions(user_id);

CREATE TABLE IF NOT EXISTS promo_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind        TEXT NOT NULL DEFAULT 'percent',
    value       REAL NOT NULL,
    max_uses    INTEGER,
    used_count  INTEGER NOT NULL DEFAULT 0,
    per_user    INTEGER NOT NULL DEFAULT 1,
    active      INTEGER NOT NULL DEFAULT 1,
    valid_until TEXT,
    comment     TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS promo_usages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    promo_id    INTEGER NOT NULL REFERENCES promo_codes(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    order_id    INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    UNIQUE(promo_id, order_id)
);

CREATE TABLE IF NOT EXISTS admin_alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    details     TEXT,
    dedupe_key  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    last_sent_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_unlink_codes (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    code_hash   TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id   INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    is_admin    INTEGER NOT NULL DEFAULT 0,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ticket_messages ON ticket_messages(ticket_id);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _username_base(value: str, fallback: int | str = "") -> str:
    base = (value or "").strip().lower()
    base = re.sub(r"[^a-z0-9_.-]+", "", base).strip("._-")
    if len(base) < 3:
        suffix = re.sub(r"[^0-9a-z]+", "", str(fallback)) or "user"
        base = f"user{suffix}"
    return base[:32]


def _migrate_usernames(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT id, email, username FROM users").fetchall()
    used = {
        str(row["username"]).lower()
        for row in rows
        if row["username"]
    }
    for row in rows:
        if row["username"]:
            continue
        base = _username_base((row["email"] or "").split("@")[0], row["id"])
        candidate = base
        suffix = 2
        while candidate.lower() in used:
            tail = f"-{suffix}"
            candidate = base[: 32 - len(tail)] + tail
            suffix += 1
        conn.execute("UPDATE users SET username = ? WHERE id = ?", (candidate, row["id"]))
        used.add(candidate.lower())


def _migrate(conn: sqlite3.Connection) -> None:
    _ensure_column(conn, "hosts", "verify_tls", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "hosts", "flow", "TEXT DEFAULT ''")
    _ensure_column(conn, "orders", "referral_paid", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "orders", "balance_credited", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "orders", "public_id", "TEXT")
    _ensure_column(conn, "orders", "payment_qr", "TEXT")
    _ensure_column(conn, "orders", "payment_token", "TEXT")
    _ensure_column(conn, "users", "referral_balance", "REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "users", "username", "TEXT")
    _ensure_column(conn, "users", "telegram_id", "INTEGER")
    _ensure_column(conn, "users", "telegram_username", "TEXT")
    _ensure_column(conn, "users", "notify_expiry", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(conn, "users", "trial_used_at", "TEXT")
    _ensure_column(conn, "users", "avatar_url", "TEXT")
    _ensure_column(conn, "users", "has_password", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(conn, "users", "email_verified", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(conn, "plans", "device_limit", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "plans", "device_limit_type", "TEXT NOT NULL DEFAULT 'ip'")
    _ensure_column(conn, "plans", "traffic_limit_gb", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "plans", "traffic_renewal_mode", "TEXT NOT NULL DEFAULT 'reset'")
    _ensure_column(conn, "plans", "traffic_mode", "TEXT NOT NULL DEFAULT 'total'")
    _ensure_column(conn, "plans", "start_on_first_use", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "plans", "is_featured", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "plans", "duration_value", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(conn, "plans", "duration_unit", "TEXT NOT NULL DEFAULT 'month'")
    _ensure_column(conn, "plans", "duration_options", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "orders", "duration_value", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "orders", "duration_unit", "TEXT NOT NULL DEFAULT 'month'")
    _ensure_column(conn, "orders", "idempotency_key", "TEXT")
    _ensure_column(conn, "orders", "subscription_code", "TEXT NOT NULL DEFAULT ''")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_idempotency "
        "ON orders(idempotency_key) WHERE idempotency_key IS NOT NULL"
    )
    _ensure_column(conn, "vpn_keys", "device_limit", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "plan_id", "INTEGER")
    _ensure_column(conn, "vpn_keys", "traffic_limit_gb", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "traffic_mode", "TEXT NOT NULL DEFAULT 'fixed'")
    _ensure_column(conn, "vpn_keys", "traffic_quota_gb", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "traffic_period_days", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "traffic_period_started_at", "TEXT")
    _ensure_column(conn, "vpn_keys", "title", "TEXT")
    _ensure_column(conn, "vpn_keys", "device_limit_type", "TEXT")
    _ensure_column(conn, "vpn_keys", "renewal_lock_until", "TEXT")
    _ensure_column(conn, "vpn_keys", "is_trial", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "auto_renew", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "notified_expiry_at", "TEXT")
    _ensure_column(conn, "vpn_keys", "auto_renew_attempted_at", "TEXT")
    _ensure_column(conn, "vpn_keys", "pending_activation", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "pending_months", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "pending_duration_value", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "vpn_keys", "pending_duration_unit", "TEXT NOT NULL DEFAULT 'month'")
    _ensure_column(conn, "vpn_keys", "started_at", "TEXT")
    # Старые записи хранили только месяцы — переносим их в новые поля один раз.
    conn.execute(
        "UPDATE plans SET duration_value = months, duration_unit = 'month' "
        "WHERE duration_value = 1 AND duration_unit = 'month' AND months <> 1"
    )
    conn.execute(
        "UPDATE orders SET duration_value = months, duration_unit = 'month' "
        "WHERE duration_value = 0"
    )
    conn.execute(
        "UPDATE vpn_keys SET pending_duration_value = pending_months, pending_duration_unit = 'month' "
        "WHERE pending_duration_value = 0 AND pending_months > 0"
    )
    conn.execute(
        "UPDATE vpn_keys SET plan_id = ("
        "SELECT o.plan_id FROM orders o "
        "WHERE o.key_id = vpn_keys.id AND o.plan_id IS NOT NULL AND o.kind = 'purchase' "
        "ORDER BY o.id DESC LIMIT 1"
        ") WHERE plan_id IS NULL"
    )
    _migrate_usernames(conn)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username "
        "ON users(username COLLATE NOCASE)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_telegram "
        "ON users(telegram_id) WHERE telegram_id IS NOT NULL"
    )
    # У пользователя может быть только одно незакрытое обращение.
    seen_users: set[int] = set()
    for row in conn.execute(
        "SELECT id, user_id FROM tickets WHERE status <> 'closed' "
        "ORDER BY updated_at DESC, id DESC"
    ).fetchall():
        user_id = int(row["user_id"])
        if user_id in seen_users:
            conn.execute(
                "UPDATE tickets SET status = 'closed', updated_at = ? WHERE id = ?",
                (utcnow(), row["id"]),
            )
        else:
            seen_users.add(user_id)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_one_active "
        "ON tickets(user_id) WHERE status <> 'closed'"
    )
    theme_row = conn.execute(
        "SELECT value FROM settings WHERE key = 'theme'"
    ).fetchone()
    color_row = conn.execute(
        "SELECT value FROM settings WHERE key = 'theme_color'"
    ).fetchone()
    if theme_row and theme_row["value"] in {"default", "classic", "auto"}:
        conn.execute("UPDATE settings SET value = 'dark' WHERE key = 'theme'")
    if theme_row and theme_row["value"] == "anime":
        conn.execute("UPDATE settings SET value = 'dark' WHERE key = 'theme'")
        theme_row = conn.execute(
            "SELECT value FROM settings WHERE key = 'theme'"
        ).fetchone()
    if (
        theme_row
        and theme_row["value"] == "dark"
        and color_row is None
    ):
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('theme_color', 'pink')"
        )


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
    logger.info("База данных готова: %s", DB_PATH)


# ---------------------------------------------------------------------------
# Настройки
# ---------------------------------------------------------------------------

def get_settings() -> dict[str, str]:
    with connect() as conn:
        cur = conn.execute("SELECT key, value FROM settings")
        result: dict[str, str] = {}
        for row in cur.fetchall():
            value = row["value"] if row["value"] is not None else ""
            if row["key"] in SENSITIVE_SETTINGS:
                value = decrypt(value) or ""
            result[row["key"]] = value
        return result


def get_setting(key: str, default: str = "") -> str:
    with connect() as conn:
        cur = conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cur.fetchone()
        if row is None or row["value"] is None:
            return default
        value = str(row["value"])
        if key in SENSITIVE_SETTINGS:
            value = decrypt(value) or ""
        return value


def set_setting(key: str, value: str) -> None:
    stored = encrypt(value) if key in SENSITIVE_SETTINGS else value
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, stored),
        )


def set_settings(values: dict[str, str]) -> None:
    with connect() as conn:
        for key, value in values.items():
            stored = encrypt(value) if key in SENSITIVE_SETTINGS else (value or "")
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, stored),
            )


def claim_admin_alert(
    kind: str,
    title: str,
    details: str,
    dedupe_key: str,
    cooldown_seconds: int = 1800,
) -> bool:
    """Регистрирует проблему и разрешает отправку не чаще cooldown_seconds."""
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat(timespec="seconds")
    cutoff = (now - timedelta(seconds=max(0, int(cooldown_seconds)))).isoformat(
        timespec="seconds"
    )
    with connect() as conn:
        row = conn.execute(
            "SELECT last_sent_at FROM admin_alerts WHERE dedupe_key = ?",
            (dedupe_key,),
        ).fetchone()
        if row and str(row["last_sent_at"] or "") > cutoff:
            return False
        conn.execute(
            """
            INSERT INTO admin_alerts
                (kind, title, details, dedupe_key, created_at, last_sent_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(dedupe_key) DO UPDATE SET
                kind = excluded.kind,
                title = excluded.title,
                details = excluded.details,
                last_sent_at = excluded.last_sent_at
            """,
            (kind, title, details, dedupe_key, now_iso, now_iso),
        )
    return True


def stale_orders(cutoff_iso: str) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT o.*, u.username AS user_username, u.email AS user_email
                FROM orders o JOIN users u ON u.id = o.user_id
                WHERE o.status IN ('awaiting_payment', 'awaiting_confirmation', 'paid', 'provisioning')
                  AND o.created_at < ?
                ORDER BY o.created_at, o.id
                """,
                (cutoff_iso,),
            )
        )


def reset_stuck_provisioning(cutoff_iso: str) -> list[dict[str, Any]]:
    """Возвращает заказы, зависшие в provisioning, обратно в paid для повторной выдачи."""
    with connect() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM orders WHERE status = 'provisioning' AND updated_at < ?",
                (cutoff_iso,),
            )
        )
        for row in rows:
            conn.execute(
                "UPDATE orders SET status = 'paid', updated_at = ? "
                "WHERE id = ? AND status = 'provisioning'",
                (utcnow(), int(row["id"])),
            )
    return rows


def set_telegram_unlink_code(
    user_id: int, code_hash: str, expires_at: str
) -> None:
    now = utcnow()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO telegram_unlink_codes
                (user_id, code_hash, expires_at, attempts, created_at)
            VALUES (?, ?, ?, 0, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                code_hash = excluded.code_hash,
                expires_at = excluded.expires_at,
                attempts = 0,
                created_at = excluded.created_at
            """,
            (int(user_id), code_hash, expires_at, now),
        )


def get_telegram_unlink_code(user_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute(
                "SELECT * FROM telegram_unlink_codes WHERE user_id = ?",
                (int(user_id),),
            )
        )


def increment_telegram_unlink_attempts(user_id: int) -> int:
    with connect() as conn:
        conn.execute(
            "UPDATE telegram_unlink_codes SET attempts = attempts + 1 WHERE user_id = ?",
            (int(user_id),),
        )
        row = conn.execute(
            "SELECT attempts FROM telegram_unlink_codes WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
    return int(row["attempts"]) if row else 0


def delete_telegram_unlink_code(user_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "DELETE FROM telegram_unlink_codes WHERE user_id = ?", (int(user_id),)
        )


def setting_bool(key: str, default: bool = False) -> bool:
    raw = get_setting(key, "1" if default else "0").strip().lower()
    return raw in {"1", "true", "yes", "on", "да"}


# ---------------------------------------------------------------------------
# Пользователи
# ---------------------------------------------------------------------------

def _new_referral_code() -> str:
    return secrets.token_hex(4)


def count_users() -> int:
    with connect() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def create_user(
    email: str,
    password_hash: str,
    name: str = "",
    referred_by_code: str = "",
    username: str = "",
    telegram_id: int | None = None,
    telegram_username: str = "",
    avatar_url: str = "",
    has_password: int = 1,
    email_verified: int = 1,
    allow_username_suffix: bool = True,
) -> tuple[dict[str, Any] | None, bool]:
    """Создаёт пользователя. Возвращает (user, is_first_admin).

    Логин (username) уникален без учёта регистра. Если он не передан,
    генерируется из e-mail. Первый зарегистрированный пользователь
    становится администратором.
    """
    email = email.strip().lower()
    now = utcnow()
    desired = _username_base(username or email.split("@")[0], "")
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        referrer = None
        if referred_by_code:
            row = conn.execute(
                "SELECT id FROM users WHERE referral_code = ? COLLATE NOCASE",
                (referred_by_code.strip(),),
            ).fetchone()
            if row:
                referrer = int(row["id"])
        total = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        is_admin = 1 if total == 0 else 0
        code = _new_referral_code()
        for _ in range(20):
            exists = conn.execute(
                "SELECT 1 FROM users WHERE referral_code = ?", (code,)
            ).fetchone()
            if not exists:
                break
            code = _new_referral_code()
        login = desired
        suffix = 2
        while conn.execute(
            "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (login,)
        ).fetchone():
            if not allow_username_suffix:
                conn.rollback()
                return None, False
            tail = f"-{suffix}"
            login = desired[: 32 - len(tail)] + tail
            suffix += 1
        try:
            cur = conn.execute(
                """
                INSERT INTO users
                    (email, username, password_hash, name, telegram_id,
                     telegram_username, avatar_url, has_password, email_verified,
                     is_admin, referral_code, referred_by, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    email, login, password_hash,
                    name.strip() or login,
                    int(telegram_id) if telegram_id else None,
                    (telegram_username or "").strip().lstrip("@"),
                    avatar_url or "",
                    1 if has_password else 0,
                    1 if email_verified else 0,
                    is_admin, code, referrer, now, now,
                ),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            return None, False
        user_id = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row), bool(is_admin)


def get_user(user_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)))


def get_user_by_email(email: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute("SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email.strip(),))
        )


def get_user_by_username(username: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                ((username or "").strip().lstrip("@"),),
            )
        )


def get_user_by_telegram_id(telegram_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute("SELECT * FROM users WHERE telegram_id = ?", (int(telegram_id),))
        )


def get_user_by_referral(code: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(conn.execute("SELECT * FROM users WHERE referral_code = ?", (code.strip(),)))


def list_users(q: str = "", page: int = 1, per_page: int = 25) -> tuple[list[dict[str, Any]], int]:
    page = max(1, int(page or 1))
    per_page = min(100, max(5, int(per_page or 25)))
    offset = (page - 1) * per_page
    where, params = "", []
    if q.strip():
        like = f"%{q.strip()}%"
        where = "WHERE email LIKE ? OR username LIKE ? OR name LIKE ? OR CAST(id AS TEXT) LIKE ?"
        params = [like, like, like, like]
    with connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM users {where}", params).fetchone()[0])
        rows = _rows(
            conn.execute(
                f"""
                SELECT u.*,
                       (SELECT COUNT(*) FROM vpn_keys k WHERE k.user_id = u.id) AS keys_count,
                       (SELECT COALESCE(SUM(total), 0) FROM orders o
                         WHERE o.user_id = u.id AND o.status = 'completed'
                           AND o.kind = 'purchase') AS spent_total
                FROM users u {where}
                ORDER BY u.id DESC LIMIT ? OFFSET ?
                """,
                [*params, per_page, offset],
            )
        )
    return rows, total


def update_user(user_id: int, **fields: Any) -> bool:
    allowed = {
        "name", "email", "username", "is_admin", "is_banned", "balance",
        "password_hash", "password_changed_at", "telegram_id",
        "telegram_username", "notify_expiry", "avatar_url", "has_password",
        "trial_used_at", "email_verified",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    sets = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        cur = conn.execute(f"UPDATE users SET {sets} WHERE id = ?", [*updates.values(), user_id])
        return cur.rowcount > 0


def claim_trial(user_id: int, used_at: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE users SET trial_used_at = ? WHERE id = ? AND trial_used_at IS NULL",
            (used_at, int(user_id)),
        )
        return cur.rowcount > 0


def touch_login(user_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utcnow(), user_id))


def adjust_balance(user_id: int, delta: float) -> float | None:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT balance FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return None
        new_balance = round(float(row["balance"]) + float(delta), 2)
        if new_balance < -0.0001:
            return None
        conn.execute("UPDATE users SET balance = ? WHERE id = ?", (new_balance, user_id))
        return new_balance


def transfer_balance(
    sender_id: int, recipient_id: int, amount: float, comment: str = ""
) -> dict[str, Any]:
    """Переводит средства между пользователями одной транзакцией."""
    amount = round(float(amount), 2)
    if sender_id == recipient_id:
        return {"ok": False, "error": "Нельзя перевести средства самому себе"}
    if not (amount > 0):
        return {"ok": False, "error": "Сумма перевода должна быть больше нуля"}
    comment = " ".join(str(comment or "").split())[:160]
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        sender = conn.execute(
            "SELECT id, username, email, balance FROM users WHERE id = ?", (sender_id,)
        ).fetchone()
        recipient = conn.execute(
            "SELECT id, username, email, balance FROM users WHERE id = ?", (recipient_id,)
        ).fetchone()
        if not sender:
            return {"ok": False, "error": "Отправитель не найден"}
        if not recipient:
            return {"ok": False, "error": "Получатель не найден"}
        sender_balance = round(float(sender["balance"]), 2)
        if sender_balance + 0.0001 < amount:
            return {"ok": False, "error": "На балансе недостаточно средств"}
        recipient_balance = round(float(recipient["balance"]), 2)
        new_sender_balance = round(sender_balance - amount, 2)
        new_recipient_balance = round(recipient_balance + amount, 2)
        conn.execute(
            "UPDATE users SET balance = ? WHERE id = ?", (new_sender_balance, sender_id)
        )
        conn.execute(
            "UPDATE users SET balance = ? WHERE id = ?", (new_recipient_balance, recipient_id)
        )
        sender_label = sender["username"] or sender["email"]
        recipient_label = recipient["username"] or recipient["email"]
        outgoing_meta = f"Получатель: {recipient_label}"
        incoming_meta = f"Отправитель: {sender_label}"
        if comment:
            outgoing_meta += f" · {comment}"
            incoming_meta += f" · {comment}"
        token = secrets.token_hex(16)
        now = utcnow()
        conn.executemany(
            """
            INSERT INTO transactions
                (payment_id, user_id, order_id, kind, amount, currency, method, status, meta, created_at)
            VALUES (?, ?, NULL, ?, ?, 'RUB', 'balance', 'paid', ?, ?)
            """,
            (
                (f"transfer:{token}:out", sender_id, "transfer_out", amount, outgoing_meta, now),
                (f"transfer:{token}:in", recipient_id, "transfer_in", amount, incoming_meta, now),
            ),
        )
    return {
        "ok": True,
        "sender_balance": new_sender_balance,
        "recipient_balance": new_recipient_balance,
    }


def set_balance(user_id: int, value: float) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE users SET balance = ? WHERE id = ?", (round(float(value), 2), user_id)
        )
        return cur.rowcount > 0


def referral_credit(user_id: int, amount: float) -> None:
    if amount <= 0:
        return
    with connect() as conn:
        conn.execute(
            "UPDATE users SET balance = balance + ?, referral_balance = referral_balance + ? WHERE id = ?",
            (round(amount, 2), round(amount, 2), user_id),
        )


def count_referrals(user_id: int) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE referred_by = ?", (int(user_id),)
        ).fetchone()
    return int(row[0]) if row else 0


def referrals_for(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT u.id, u.email, u.username, u.name, u.created_at,
                       (SELECT COALESCE(SUM(total), 0) FROM orders o
                         WHERE o.user_id = u.id AND o.status = 'completed'
                           AND o.kind = 'purchase') AS spent
                FROM users u WHERE u.referred_by = ?
                ORDER BY u.id DESC
                """,
                (user_id,),
            )
        )


# ---------------------------------------------------------------------------
# Сессии
# ---------------------------------------------------------------------------

def create_session(token_hash: str, user_id: int, days: int, ip: str, user_agent: str) -> None:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=max(1, days))
    with connect() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at, ip, user_agent) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (token_hash, user_id, now.isoformat(timespec="seconds"),
             expires.isoformat(timespec="seconds"), ip[:64], user_agent[:255]),
        )


def get_session(token_hash: str) -> dict[str, Any] | None:
    now = utcnow()
    with connect() as conn:
        row = conn.execute(
            """
            SELECT s.token_hash, s.expires_at, u.*
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
            """,
            (token_hash, now),
        ).fetchone()
        return dict(row) if row else None


def delete_session(token_hash: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def user_sessions(user_id: int) -> list[dict[str, Any]]:
    now = utcnow()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT token_hash, created_at, expires_at, ip, user_agent
            FROM sessions
            WHERE user_id = ? AND expires_at > ?
            ORDER BY created_at DESC
            """,
            (user_id, now),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_user_session(user_id: int, token_hash: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash = ?",
            (user_id, token_hash),
        )
        return cur.rowcount > 0


def delete_user_device_sessions(user_id: int, ip: str, user_agent: str) -> None:
    with connect() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND ip = ? AND user_agent = ?",
            (user_id, ip[:64], user_agent[:255]),
        )


def delete_user_sessions(user_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def delete_user_account(user_id: int) -> bool:
    """Удаляет аккаунт и все связанные с ним данные магазина."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE users SET referred_by = NULL WHERE referred_by = ?",
            (user_id,),
        )
        conn.execute(
            "DELETE FROM ticket_messages WHERE user_id = ? "
            "OR ticket_id IN (SELECT id FROM tickets WHERE user_id = ?)",
            (user_id, user_id),
        )
        conn.execute("DELETE FROM tickets WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM transactions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM orders WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM vpn_keys WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM promo_usages WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM password_resets WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM email_verifications WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        deleted = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return deleted.rowcount > 0


def cleanup_sessions(days: int = 45) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    with connect() as conn:
        conn.execute(
            "DELETE FROM pending_registrations WHERE expires_at <= ? OR used_at IS NOT NULL",
            (utcnow(),),
        )
        cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (cutoff,))
        return cur.rowcount


# ---------------------------------------------------------------------------
# Восстановление пароля
# ---------------------------------------------------------------------------

def create_password_reset(user_id: int, token_hash: str, ttl_minutes: int) -> None:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=max(10, ttl_minutes))
    with connect() as conn:
        conn.execute("DELETE FROM password_resets WHERE user_id = ?", (user_id,))
        conn.execute(
            "INSERT INTO password_resets (user_id, token_hash, created_at, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (user_id, token_hash, now.isoformat(timespec="seconds"),
             expires.isoformat(timespec="seconds")),
        )


def get_password_reset(token_hash: str) -> dict[str, Any] | None:
    now = utcnow()
    with connect() as conn:
        row = conn.execute(
            """
            SELECT r.*, u.email, u.username
            FROM password_resets r JOIN users u ON u.id = r.user_id
            WHERE r.token_hash = ? AND r.used_at IS NULL AND r.expires_at > ?
            """,
            (token_hash, now),
        ).fetchone()
        return dict(row) if row else None


def consume_password_reset(reset_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE password_resets SET used_at = ? WHERE id = ?", (utcnow(), reset_id)
        )


def create_email_verification(
    user_id: int,
    email: str,
    purpose: str,
    token_hash: str,
    ttl_minutes: int = 1440,
) -> None:
    purpose = purpose if purpose in {"register", "change"} else "register"
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=max(10, int(ttl_minutes)))
    with connect() as conn:
        conn.execute(
            "DELETE FROM email_verifications WHERE user_id = ? AND purpose = ? AND used_at IS NULL",
            (int(user_id), purpose),
        )
        conn.execute(
            "INSERT INTO email_verifications "
            "(user_id, email, purpose, token_hash, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(user_id),
                email.strip().lower(),
                purpose,
                token_hash,
                now.isoformat(timespec="seconds"),
                expires.isoformat(timespec="seconds"),
            ),
        )


def get_email_verification(token_hash: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT v.*, u.email AS current_email, u.username, u.is_banned
            FROM email_verifications v JOIN users u ON u.id = v.user_id
            WHERE v.token_hash = ? AND v.used_at IS NULL AND v.expires_at > ?
            """,
            (token_hash, utcnow()),
        ).fetchone()
    return dict(row) if row else None


def pending_email_change(user_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM email_verifications "
            "WHERE user_id = ? AND purpose = 'change' AND used_at IS NULL AND expires_at > ? "
            "ORDER BY id DESC LIMIT 1",
            (int(user_id), utcnow()),
        ).fetchone()
    return dict(row) if row else None


def delete_email_verifications(user_id: int, purpose: str | None = None) -> None:
    with connect() as conn:
        if purpose:
            conn.execute(
                "DELETE FROM email_verifications WHERE user_id = ? AND purpose = ?",
                (int(user_id), purpose),
            )
        else:
            conn.execute(
                "DELETE FROM email_verifications WHERE user_id = ?", (int(user_id),)
            )


PENDING_REGISTRATION_TTL_MINUTES = 1440


def cleanup_pending_registrations() -> int:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM pending_registrations WHERE expires_at <= ? OR used_at IS NOT NULL",
            (utcnow(),),
        )
        return cur.rowcount


def _pending_expiry(ttl_minutes: int = PENDING_REGISTRATION_TTL_MINUTES) -> str:
    return (
        datetime.now(timezone.utc)
        + timedelta(minutes=max(10, int(ttl_minutes)))
    ).isoformat(timespec="seconds")


def get_pending_registration_by_email(email: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM pending_registrations "
            "WHERE email = ? COLLATE NOCASE AND used_at IS NULL AND expires_at > ? "
            "ORDER BY id DESC LIMIT 1",
            ((email or "").strip(), utcnow()),
        ).fetchone()
    return dict(row) if row else None


def get_pending_registration_by_username(username: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM pending_registrations "
            "WHERE username = ? COLLATE NOCASE AND used_at IS NULL AND expires_at > ? "
            "ORDER BY id DESC LIMIT 1",
            ((username or "").strip().lstrip("@"), utcnow()),
        ).fetchone()
    return dict(row) if row else None


def get_pending_registration_by_login(value: str) -> dict[str, Any] | None:
    login = (value or "").strip().lstrip("@")
    if not login:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM pending_registrations "
            "WHERE (email = ? COLLATE NOCASE OR username = ? COLLATE NOCASE) "
            "AND used_at IS NULL AND expires_at > ? "
            "ORDER BY id DESC LIMIT 1",
            (login, login, utcnow()),
        ).fetchone()
    return dict(row) if row else None


def get_pending_registration_by_token_hash(token_hash: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM pending_registrations "
            "WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
            (token_hash, utcnow()),
        ).fetchone()
    return dict(row) if row else None


def create_pending_registration(
    *,
    email: str,
    username: str,
    name: str,
    password_hash: str,
    ref_code: str,
    token_hash: str,
    ttl_minutes: int = PENDING_REGISTRATION_TTL_MINUTES,
) -> dict[str, Any] | None:
    email = (email or "").strip().lower()
    username = (username or "").strip().lstrip("@")
    if not email or not username or not token_hash:
        return None
    cleanup_pending_registrations()
    now = utcnow()
    expires = _pending_expiry(ttl_minutes)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM users WHERE email = ? COLLATE NOCASE", (email,)
        ).fetchone() or conn.execute(
            "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username,)
        ).fetchone():
            conn.rollback()
            return None
        if conn.execute(
            "SELECT 1 FROM pending_registrations "
            "WHERE username = ? COLLATE NOCASE AND email <> ? COLLATE NOCASE "
            "AND used_at IS NULL",
            (username, email),
        ).fetchone():
            conn.rollback()
            return None
        conn.execute(
            "DELETE FROM pending_registrations WHERE email = ? COLLATE NOCASE",
            (email,),
        )
        try:
            cur = conn.execute(
                "INSERT INTO pending_registrations "
                "(email, username, name, password_hash, ref_code, token_hash, "
                " created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    email,
                    username,
                    (name or "").strip() or username,
                    password_hash,
                    (ref_code or "").strip(),
                    token_hash,
                    now,
                    expires,
                ),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            return None
        conn.commit()
        row = conn.execute(
            "SELECT * FROM pending_registrations WHERE id = ?",
            (int(cur.lastrowid),),
        ).fetchone()
    return dict(row) if row else None


def update_pending_registration_token(
    pending_id: int,
    token_hash: str,
    ttl_minutes: int = PENDING_REGISTRATION_TTL_MINUTES,
) -> bool:
    now = utcnow()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE pending_registrations "
            "SET token_hash = ?, created_at = ?, expires_at = ?, used_at = NULL "
            "WHERE id = ? AND used_at IS NULL",
            (token_hash, now, _pending_expiry(ttl_minutes), int(pending_id)),
        )
        return cur.rowcount > 0


def claim_pending_registration(token_hash: str) -> dict[str, Any] | None:
    now = utcnow()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM pending_registrations "
            "WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
            (token_hash, now),
        ).fetchone()
        if not row:
            conn.rollback()
            return None
        cur = conn.execute(
            "UPDATE pending_registrations SET used_at = ? "
            "WHERE id = ? AND used_at IS NULL",
            (now, int(row["id"])),
        )
        if cur.rowcount == 0:
            conn.rollback()
            return None
        conn.commit()
    return dict(row)


def delete_pending_registration(pending_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "DELETE FROM pending_registrations WHERE id = ?", (int(pending_id),)
        )


# ---------------------------------------------------------------------------
# Восстановление базы из загруженного файла
# ---------------------------------------------------------------------------

REQUIRED_TABLES = {
    "users", "sessions", "hosts", "plans", "vpn_keys", "orders",
    "transactions", "settings",
}


def validate_database_file(path: Path) -> None:
    """Проверяет, что загруженный файл — совместимая SQLite-база магазина."""
    with path.open("rb") as fh:
        if fh.read(16) != b"SQLite format 3\x00":
            raise ValueError("Это не файл SQLite")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        check = conn.execute("PRAGMA quick_check").fetchone()
        if not check or check[0] != "ok":
            raise ValueError("База повреждена")
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        missing = REQUIRED_TABLES - tables
        if missing:
            raise ValueError("В базе не хватает таблиц: " + ", ".join(sorted(missing)))
        users = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        if users <= 0:
            raise ValueError("В базе нет пользователей — восстановление небезопасно")
    finally:
        conn.close()


def restore_database_file(path: Path) -> Path:
    """Заменяет текущую БД загруженной, предварительно делая резервную копию."""
    validate_database_file(path)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = BACKUP_DIR / f"shop-before-restore-{stamp}.db"

    current = sqlite3.connect(DB_PATH, timeout=30)
    backup_target = sqlite3.connect(backup_path)
    try:
        with backup_target:
            current.backup(backup_target)
    finally:
        current.close()
        backup_target.close()

    source = sqlite3.connect(path)
    target = sqlite3.connect(DB_PATH, timeout=30)
    try:
        with target:
            source.backup(target)
    finally:
        source.close()
        target.close()

    checkpoint = sqlite3.connect(DB_PATH, timeout=30)
    try:
        checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        checkpoint.close()

    with connect() as conn:
        conn.execute("DELETE FROM sessions")
    return backup_path


# ---------------------------------------------------------------------------
# Хосты и тарифы
# ---------------------------------------------------------------------------

def create_host(
    name: str,
    panel_url: str,
    api_token: str,
    inbound_ids: str,
    subscription_base: str = "",
    server_label: str = "",
    flag: str = "🌍",
    is_active: int = 1,
    sort_order: int = 0,
    verify_tls: int = 0,
    flow: str = "",
) -> int:
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO hosts (name, panel_url, api_token, inbound_ids,
                               subscription_base, server_label, flag, flow,
                               verify_tls, is_active, sort_order, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name.strip(), panel_url.strip().rstrip("/"), encrypt(api_token.strip()),
                inbound_ids.strip(), subscription_base.strip().rstrip("/"),
                server_label.strip(), (flag or "🌍").strip(), flow.strip(),
                int(verify_tls), int(is_active), int(sort_order), utcnow(),
            ),
        )
        return int(cur.lastrowid)


def update_host(host_id: int, **fields: Any) -> bool:
    allowed = {
        "name", "panel_url", "api_token", "inbound_ids", "subscription_base",
        "server_label", "flag", "is_active", "sort_order", "verify_tls", "flow",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "api_token" in updates:
        updates["api_token"] = encrypt(str(updates["api_token"]).strip())
    if "panel_url" in updates:
        updates["panel_url"] = str(updates["panel_url"]).strip().rstrip("/")
    if "subscription_base" in updates:
        updates["subscription_base"] = str(updates["subscription_base"]).strip().rstrip("/")
    if not updates:
        return False
    sets = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        cur = conn.execute(f"UPDATE hosts SET {sets} WHERE id = ?", [*updates.values(), host_id])
        return cur.rowcount > 0


def delete_host(host_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM hosts WHERE id = ?", (host_id,))


def get_host(host_id: int, *, decrypt_token: bool = True) -> dict[str, Any] | None:
    with connect() as conn:
        host = _one(conn.execute("SELECT * FROM hosts WHERE id = ?", (host_id,)))
    if host and decrypt_token:
        host["api_token"] = decrypt(host.get("api_token")) or ""
    return host


def list_hosts(active_only: bool = False, *, decrypt_token: bool = False) -> list[dict[str, Any]]:
    query = "SELECT * FROM hosts"
    if active_only:
        query += " WHERE is_active = 1"
    query += " ORDER BY sort_order, id"
    with connect() as conn:
        hosts = _rows(conn.execute(query))
    for host in hosts:
        host["inbound_list"] = parse_inbound_ids(host.get("inbound_ids"))
        host["api_token_set"] = bool(host.get("api_token"))
        if decrypt_token:
            host["api_token"] = decrypt(host.get("api_token")) or ""
        else:
            host["api_token"] = ""
    return hosts


def parse_inbound_ids(raw: str | None) -> list[int]:
    result: list[int] = []
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            value = int(part)
            if value not in result:
                result.append(value)
    return result


def get_host_inbound_meta(host_id: int) -> dict[int, dict[str, Any]]:
    """Ручные настройки стран/порядка/видимости inbound'ов сервера."""
    with connect() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM host_inbound_meta WHERE host_id = ? ORDER BY sort_order, inbound_id",
                (host_id,),
            )
        )
    return {int(row["inbound_id"]): row for row in rows}


def save_host_inbound_meta(host_id: int, items: list[dict[str, Any]]) -> None:
    now = utcnow()
    with connect() as conn:
        for item in items:
            inbound_id = int(item.get("inbound_id") or 0)
            if inbound_id <= 0:
                continue
            conn.execute(
                """
                INSERT INTO host_inbound_meta
                    (host_id, inbound_id, country_code, country_name, sort_order, is_visible, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(host_id, inbound_id) DO UPDATE SET
                    country_code = excluded.country_code,
                    country_name = excluded.country_name,
                    sort_order = excluded.sort_order,
                    is_visible = excluded.is_visible,
                    updated_at = excluded.updated_at
                """,
                (
                    host_id,
                    inbound_id,
                    str(item.get("country_code") or "").strip()[:8],
                    str(item.get("country_name") or "").strip()[:80],
                    int(item.get("sort_order") or 0),
                    1 if item.get("is_visible") else 0,
                    now,
                ),
            )


def create_plan(
    host_id: int,
    name: str,
    months: int,
    price: float,
    old_price: float | None = None,
    features: str = "",
    badge: str = "",
    is_active: int = 1,
    sort_order: int = 0,
    device_limit: int = 0,
    device_limit_type: str = "ip",
    traffic_limit_gb: int = 0,
    traffic_renewal_mode: str = "reset",
    traffic_mode: str = "total",
    start_on_first_use: int = 0,
    duration_value: int | None = None,
    duration_unit: str = DEFAULT_DURATION_UNIT,
    is_featured: int = 0,
    duration_options: list[dict[str, Any]] | str | None = None,
) -> int:
    from .pricing import parse_duration_options

    value, unit = normalize_duration(
        months if duration_value is None else duration_value,
        DEFAULT_DURATION_UNIT if duration_value is None else duration_unit,
    )
    options = parse_duration_options(
        duration_options,
        fallback={"duration_value": value, "duration_unit": unit, "price": price, "old_price": old_price},
    )
    if options:
        first = options[0]
        value, unit = first["value"], first["unit"]
        price = first["price"]
        old_price = first["old_price"]
    months_compat = max(1, round(duration_to_months(value, unit)))
    featured = 1 if is_featured else 0
    limit_type = device_limit_type if device_limit_type in {"ip", "hwid"} else "ip"
    renewal_mode = (
        traffic_renewal_mode if traffic_renewal_mode in {"reset", "carry"} else "reset"
    )
    traffic_mode = traffic_mode if traffic_mode in {"periodic", "total", "fixed"} else "total"
    with connect() as conn:
        if featured:
            conn.execute(
                "UPDATE plans SET is_featured = 0 WHERE host_id = ?", (int(host_id),)
            )
        cur = conn.execute(
            """
            INSERT INTO plans (host_id, name, months, duration_value, duration_unit,
                               price, old_price, features, badge, is_active,
                               sort_order, device_limit, device_limit_type, traffic_limit_gb,
                               traffic_renewal_mode, traffic_mode, start_on_first_use, is_featured,
                               duration_options, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(host_id), name.strip(), months_compat, value, unit,
                round(float(price), 2),
                (round(float(old_price), 2) if old_price else None),
                features.strip(), badge.strip(), int(is_active), int(sort_order),
                max(0, int(device_limit)), limit_type, max(0, int(traffic_limit_gb)),
                renewal_mode, traffic_mode, 1 if start_on_first_use else 0, featured,
                json.dumps(options, ensure_ascii=False) if options else "", utcnow(),
            ),
        )
        return int(cur.lastrowid)


def update_plan(plan_id: int, **fields: Any) -> bool:
    from .pricing import parse_duration_options

    allowed = {"host_id", "name", "months", "duration_value", "duration_unit",
               "price", "old_price", "features", "badge", "is_active",
               "sort_order", "device_limit", "device_limit_type", "traffic_limit_gb",
               "traffic_renewal_mode", "traffic_mode", "start_on_first_use", "is_featured",
               "duration_options"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    current = get_plan(plan_id) or {}
    if "duration_options" in updates:
        fallback = {
            "duration_value": updates.get("duration_value", current.get("duration_value") or current.get("months") or 1),
            "duration_unit": updates.get("duration_unit", current.get("duration_unit") or DEFAULT_DURATION_UNIT),
            "price": updates.get("price", current.get("price") or 0),
            "old_price": updates.get("old_price", current.get("old_price")),
        }
        options = parse_duration_options(updates["duration_options"], fallback=fallback)
        if options:
            first = options[0]
            updates["duration_value"] = first["value"]
            updates["duration_unit"] = first["unit"]
            updates["price"] = first["price"]
            updates["old_price"] = first["old_price"]
            updates["months"] = max(1, round(duration_to_months(first["value"], first["unit"])))
            updates["duration_options"] = json.dumps(options, ensure_ascii=False)
        else:
            updates.pop("duration_options", None)
    elif any(k in updates for k in ("duration_value", "duration_unit", "months", "price", "old_price")):
        # Изменили базовый срок/цену без списка — оставляем один вариант срока.
        fallback = {
            "duration_value": updates.get("duration_value", current.get("duration_value") or current.get("months") or 1),
            "duration_unit": updates.get("duration_unit", current.get("duration_unit") or DEFAULT_DURATION_UNIT),
            "price": updates.get("price", current.get("price") or 0),
            "old_price": updates.get("old_price", current.get("old_price")),
        }
        options = parse_duration_options(None, fallback=fallback)
        if options:
            updates["duration_options"] = json.dumps(options, ensure_ascii=False)
    if "duration_value" in updates or "duration_unit" in updates:
        value, unit = normalize_duration(
            updates.get("duration_value", current.get("duration_value") or 1),
            updates.get("duration_unit", current.get("duration_unit") or DEFAULT_DURATION_UNIT),
        )
        updates["duration_value"] = value
        updates["duration_unit"] = unit
        updates["months"] = max(1, round(duration_to_months(value, unit)))
    elif "months" in updates:
        value, unit = normalize_duration(updates["months"], DEFAULT_DURATION_UNIT)
        updates["months"] = max(1, round(duration_to_months(value, unit)))
        updates["duration_value"] = value
        updates["duration_unit"] = unit
    if "price" in updates:
        updates["price"] = round(float(updates["price"]), 2)
    if "old_price" in updates:
        updates["old_price"] = round(float(updates["old_price"]), 2) if updates["old_price"] else None
    if "months" in updates:
        updates["months"] = int(updates["months"])
    if "device_limit" in updates:
        updates["device_limit"] = max(0, int(updates["device_limit"]))
    if "device_limit_type" in updates:
        updates["device_limit_type"] = (
            updates["device_limit_type"] if updates["device_limit_type"] in {"ip", "hwid"} else "ip"
        )
    if "traffic_limit_gb" in updates:
        updates["traffic_limit_gb"] = max(0, int(updates["traffic_limit_gb"]))
    if "traffic_renewal_mode" in updates:
        updates["traffic_renewal_mode"] = (
            updates["traffic_renewal_mode"]
            if updates["traffic_renewal_mode"] in {"reset", "carry"}
            else "reset"
        )
    if "traffic_mode" in updates:
        updates["traffic_mode"] = (
            updates["traffic_mode"]
            if updates["traffic_mode"] in {"periodic", "total", "fixed"}
            else "total"
        )
    if "start_on_first_use" in updates:
        updates["start_on_first_use"] = 1 if updates["start_on_first_use"] else 0
    if "is_featured" in updates:
        updates["is_featured"] = 1 if updates["is_featured"] else 0
    sets = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        if updates.get("is_featured"):
            current = get_plan(plan_id) or {}
            host_id = int(updates.get("host_id") or current.get("host_id") or 0)
            conn.execute(
                "UPDATE plans SET is_featured = 0 WHERE host_id = ? AND id <> ?",
                (host_id, plan_id),
            )
        cur = conn.execute(f"UPDATE plans SET {sets} WHERE id = ?", [*updates.values(), plan_id])
        return cur.rowcount > 0


def delete_plan(plan_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM plans WHERE id = ?", (plan_id,))


def _enrich_plan(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    """Добавляет к тарифу список вариантов срока и подставляет базовый (первый) вариант."""
    if not plan:
        return None
    from .pricing import plan_price_options

    data = dict(plan)
    options = plan_price_options(data)
    data["price_options"] = options
    if options:
        first = options[0]
        data["price"] = first["price"]
        data["old_price"] = first["old_price"]
        data["duration_value"] = first["value"]
        data["duration_unit"] = first["unit"]
        data["months"] = max(1, round(duration_to_months(first["value"], first["unit"])))
        data["per_month"] = first["per_month"]
        data["discount_percent"] = first["discount_percent"]
    return data


def get_plan(plan_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _enrich_plan(_one(
            conn.execute(
                """
                SELECT p.*, h.name AS host_name, h.server_label, h.flag,
                       h.is_active AS host_active, h.subscription_base
                FROM plans p JOIN hosts h ON h.id = p.host_id
                WHERE p.id = ?
                """,
                (plan_id,),
            )
        ))


def list_plans(active_only: bool = True) -> list[dict[str, Any]]:
    query = """
        SELECT p.*, h.name AS host_name, h.server_label, h.flag,
               h.is_active AS host_active, h.sort_order AS host_sort
        FROM plans p JOIN hosts h ON h.id = p.host_id
    """
    if active_only:
        query += " WHERE p.is_active = 1 AND h.is_active = 1"
    query += " ORDER BY h.sort_order, h.id, p.sort_order, p.months, p.price"
    with connect() as conn:
        return [_enrich_plan(row) for row in _rows(conn.execute(query))]


def plans_by_host(active_only: bool = True) -> list[dict[str, Any]]:
    plans = list_plans(active_only=active_only)
    grouped: dict[int, dict[str, Any]] = {}
    for plan in plans:
        host_id = int(plan["host_id"])
        group = grouped.setdefault(
            host_id,
            {
                "host_id": host_id,
                "host_name": plan["host_name"],
                "server_label": plan.get("server_label") or "",
                "flag": plan.get("flag") or "🌍",
                "plans": [],
            },
        )
        group["plans"].append(plan)
    return list(grouped.values())


# ---------------------------------------------------------------------------
# Ключи
# ---------------------------------------------------------------------------

def create_key(
    user_id: int,
    host_id: int,
    client_uuid: str,
    sub_token: str,
    email: str,
    expiry_at: str,
    comment: str = "",
    device_limit: int = 0,
    device_limit_type: str | None = None,
    traffic_limit_gb: int = 0,
    is_trial: int = 0,
    pending_activation: int = 0,
    pending_months: int = 0,
    pending_duration_value: int = 0,
    pending_duration_unit: str = DEFAULT_DURATION_UNIT,
    plan_id: int | None = None,
    traffic_mode: str = "fixed",
    traffic_quota_gb: int = 0,
    traffic_period_days: int = 0,
    traffic_period_started_at: str | None = None,
) -> int:
    now = utcnow()
    traffic_mode = traffic_mode if traffic_mode in {"periodic", "total", "fixed"} else "fixed"
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO vpn_keys (user_id, host_id, plan_id, client_uuid, sub_token,
                                  email, expiry_at, created_at, updated_at, comment,
                                  device_limit, device_limit_type, traffic_limit_gb,
                                  traffic_mode, traffic_quota_gb, traffic_period_days,
                                  traffic_period_started_at,
                                  is_trial, pending_activation, pending_months,
                                  pending_duration_value, pending_duration_unit)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, host_id, plan_id, client_uuid, sub_token, email, expiry_at, now, now,
             comment, max(0, int(device_limit)),
             device_limit_type if device_limit_type in {"ip", "hwid"} else None,
             max(0, int(traffic_limit_gb)), traffic_mode,
             max(0, int(traffic_quota_gb)), max(0, int(traffic_period_days)),
             traffic_period_started_at, 1 if is_trial else 0,
             1 if pending_activation else 0, max(0, int(pending_months)),
             max(0, int(pending_duration_value)), pending_duration_unit),
        )
        return int(cur.lastrowid)


def update_key(key_id: int, **fields: Any) -> bool:
    allowed = {
        "client_uuid", "sub_token", "expiry_at", "comment", "email", "host_id",
        "plan_id", "title", "device_limit", "traffic_limit_gb", "pending_activation",
        "pending_months", "pending_duration_value", "pending_duration_unit",
        "started_at", "auto_renew", "auto_renew_attempted_at",
        "notified_expiry_at", "device_limit_type", "is_trial",
        "traffic_mode", "traffic_quota_gb", "traffic_period_days",
        "traffic_period_started_at",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    updates["updated_at"] = utcnow()
    if "traffic_mode" in updates:
        updates["traffic_mode"] = (
            updates["traffic_mode"]
            if updates["traffic_mode"] in {"periodic", "total", "fixed"}
            else "fixed"
        )
    if "traffic_quota_gb" in updates:
        updates["traffic_quota_gb"] = max(0, int(updates["traffic_quota_gb"]))
    if "traffic_period_days" in updates:
        updates["traffic_period_days"] = max(0, int(updates["traffic_period_days"]))
    sets = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        cur = conn.execute(f"UPDATE vpn_keys SET {sets} WHERE id = ?", [*updates.values(), key_id])
        return cur.rowcount > 0


def delete_key(key_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM vpn_keys WHERE id = ?", (key_id,))


def clear_order_key_reference(key_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE orders SET key_id = NULL WHERE key_id = ?", (key_id,))


def keys_expired_before(cutoff: str) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT k.*, h.name AS host_name
                FROM vpn_keys k LEFT JOIN hosts h ON h.id = k.host_id
                WHERE k.expiry_at <= ?
                  AND COALESCE(k.pending_activation, 0) = 0
                ORDER BY k.expiry_at
                """,
                (cutoff,),
            )
        )


def periodic_traffic_keys(now_iso: str) -> list[dict[str, Any]]:
    """Активные ключи с трафиком, который сбрасывается каждый базовый период."""
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT * FROM vpn_keys
                WHERE traffic_mode = 'periodic'
                  AND COALESCE(pending_activation, 0) = 0
                  AND traffic_quota_gb > 0
                  AND traffic_period_days > 0
                  AND traffic_period_started_at IS NOT NULL
                  AND expiry_at > ?
                ORDER BY id
                """,
                (now_iso,),
            )
        )


def get_key(key_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        key = _one(
            conn.execute(
                """
                SELECT k.*, h.name AS host_name, h.server_label, h.flag,
                       h.panel_url, h.subscription_base
                FROM vpn_keys k JOIN hosts h ON h.id = k.host_id
                WHERE k.id = ?
                """,
                (key_id,),
            )
        )
    if key:
        _decorate_key(key)
    return key


def remaining_label(expiry_at: str | None) -> str:
    if not expiry_at:
        return "—"
    try:
        dt = datetime.fromisoformat(str(expiry_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        seconds = int((dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return "—"
    if seconds <= 0:
        return "истекла"
    if seconds < 3600:
        return f"{max(1, seconds // 60)} мин"
    if seconds < 86400:
        return f"{seconds // 3600} ч"
    return f"{seconds // 86400} дн."


UNLIMITED_EXPIRY = "2099-12-31T23:59:59+00:00"


def is_unlimited_expiry(value: str | None) -> bool:
    return str(value or "") >= "2099-01-01"


def _decorate_key(row: dict[str, Any]) -> dict[str, Any]:
    pending = bool(row.get("pending_activation"))
    row["is_pending"] = pending
    row["is_unlimited"] = is_unlimited_expiry(row.get("expiry_at"))
    if pending:
        row["is_active"] = True
        row["days_left"] = 0
        row["time_left"] = "После подключения"
        row["progress"] = 0
    elif row["is_unlimited"]:
        row["is_active"] = True
        row["days_left"] = 0
        row["time_left"] = "Бессрочно"
        row["progress"] = 100
    else:
        row["is_active"] = (row.get("expiry_at") or "") > utcnow()
        row["days_left"] = days_left(row.get("expiry_at"))
        row["time_left"] = remaining_label(row.get("expiry_at"))
        row["progress"] = _key_progress(row)
    return row


def get_key_by_email(email: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(conn.execute("SELECT * FROM vpn_keys WHERE email = ?", (email,)))


def keys_for_plan(plan_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                "SELECT * FROM vpn_keys WHERE plan_id = ? ORDER BY id",
                (int(plan_id),),
            )
        )


def user_keys(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = _rows(
            conn.execute(
                """
                SELECT k.*, h.name AS host_name, h.server_label, h.flag,
                       h.subscription_base, p.name AS plan_name
                FROM vpn_keys k JOIN hosts h ON h.id = k.host_id
                LEFT JOIN plans p ON p.id = k.plan_id
                WHERE k.user_id = ?
                ORDER BY k.expiry_at DESC, k.id DESC
                """,
                (user_id,),
            )
        )
    for row in rows:
        _decorate_key(row)
    return rows


def keys_due_auto_renew(
    now_iso: str, cutoff_iso: str, retry_before_iso: str, expired_since_iso: str = ""
) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = _rows(
            conn.execute(
                """
                SELECT * FROM vpn_keys
                WHERE auto_renew = 1
                  AND pending_activation = 0
                  AND expiry_at > ?
                  AND expiry_at <= ?
                  AND (auto_renew_attempted_at IS NULL OR auto_renew_attempted_at <= ?)
                ORDER BY expiry_at, id
                """,
                (
                    expired_since_iso or now_iso,
                    cutoff_iso,
                    retry_before_iso,
                ),
            )
        )
    for row in rows:
        _decorate_key(row)
    return rows


def keys_due_expiry_notification(
    now_iso: str, cutoff_iso: str
) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = _rows(
            conn.execute(
                """
                SELECT k.*, u.telegram_id, u.telegram_username, u.username,
                       u.email, h.name AS host_name, h.server_label,
                       p.name AS plan_name
                FROM vpn_keys k
                JOIN users u ON u.id = k.user_id
                JOIN hosts h ON h.id = k.host_id
                LEFT JOIN plans p ON p.id = k.plan_id
                WHERE u.telegram_id IS NOT NULL
                  AND u.notify_expiry = 1
                  AND k.pending_activation = 0
                  AND k.expiry_at > ?
                  AND k.expiry_at <= ?
                  AND (
                    k.notified_expiry_at IS NULL
                    OR k.notified_expiry_at <> k.expiry_at
                  )
                ORDER BY k.expiry_at, k.id
                """,
                (now_iso, cutoff_iso),
            )
        )
    for row in rows:
        _decorate_key(row)
    return rows


def claim_auto_renew_attempt(
    key_id: int, attempted_at: str, retry_before_iso: str
) -> bool:
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE vpn_keys
            SET auto_renew_attempted_at = ?, updated_at = ?
            WHERE id = ? AND auto_renew = 1
              AND (auto_renew_attempted_at IS NULL OR auto_renew_attempted_at <= ?)
            """,
            (attempted_at, utcnow(), key_id, retry_before_iso),
        )
        return cur.rowcount > 0


def set_auto_renew(key_id: int, enabled: bool) -> bool:
    return update_key(
        key_id,
        auto_renew=1 if enabled else 0,
        auto_renew_attempted_at=None,
    )


def _key_progress(row: dict[str, Any]) -> int:
    try:
        created = datetime.fromisoformat(str(row.get("created_at")).replace("Z", "+00:00"))
        expiry = datetime.fromisoformat(str(row.get("expiry_at")).replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        total = (expiry - created).total_seconds()
        left = (expiry - datetime.now(timezone.utc)).total_seconds()
        if total <= 0:
            return 0
        return max(0, min(100, int(left / total * 100)))
    except (ValueError, TypeError):
        return 0


def all_keys(q: str = "", page: int = 1, per_page: int = 30) -> tuple[list[dict[str, Any]], int]:
    page = max(1, int(page or 1))
    per_page = min(100, max(5, int(per_page or 30)))
    offset = (page - 1) * per_page
    where, params = "", []
    if q.strip():
        q = q.strip()
        like = f"%{q}%"
        where = "WHERE (k.email LIKE ? OR u.email LIKE ? OR h.name LIKE ?"
        params = [like, like, like]
        code_match = re.fullmatch(r"KZ-([0-9A-Za-z]{6})", q, flags=re.IGNORECASE)
        if code_match:
            code = code_match.group(1)
            where += " OR k.sub_token LIKE ?"
            params.append(code.lower() + "%")
            if code.isdigit():
                where += " OR k.id = ?"
                params.append(int(code))
        where += ")"
    with connect() as conn:
        total = int(
            conn.execute(
                f"SELECT COUNT(*) FROM vpn_keys k JOIN users u ON u.id = k.user_id "
                f"JOIN hosts h ON h.id = k.host_id {where}",
                params,
            ).fetchone()[0]
        )
        rows = _rows(
            conn.execute(
                f"""
                SELECT k.*, u.email AS user_email, h.name AS host_name, h.flag
                FROM vpn_keys k JOIN users u ON u.id = k.user_id
                JOIN hosts h ON h.id = k.host_id {where}
                ORDER BY k.id DESC LIMIT ? OFFSET ?
                """,
                [*params, per_page, offset],
            )
        )
    for row in rows:
        _decorate_key(row)
    return rows, total


def pending_keys() -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                "SELECT * FROM vpn_keys WHERE pending_activation = 1 ORDER BY id"
            )
        )


def keys_for_host(host_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(conn.execute("SELECT * FROM vpn_keys WHERE host_id = ?", (host_id,)))


def days_left(expiry_at: str | None) -> int:
    if not expiry_at:
        return 0
    try:
        dt = datetime.fromisoformat(expiry_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = dt - datetime.now(timezone.utc)
        return max(0, int(delta.total_seconds() // 86400))
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Заказы и транзакции
# ---------------------------------------------------------------------------

ORDER_STATUS_LABELS = {
    "created": "Ожидает оплаты",
    "awaiting_payment": "Ожидает оплаты",
    "awaiting_confirmation": "Ожидает подтверждения",
    "paid": "Оплачен",
    "provisioning": "Выдаём подписку",
    "completed": "Завершён",
    "failed": "Ошибка",
    "cancelled": "Отменён",
    "expired": "Истёк",
}

ORDER_STATUS_BADGES = {
    "created": "warning",
    "awaiting_payment": "warning",
    "awaiting_confirmation": "info",
    "paid": "info",
    "provisioning": "info",
    "completed": "success",
    "failed": "danger",
    "cancelled": "muted",
    "expired": "muted",
}


def create_order(
    *,
    user_id: int,
    kind: str,
    amount: float,
    discount: float,
    total: float,
    plan_id: int | None = None,
    host_id: int | None = None,
    key_id: int | None = None,
    months: int = 0,
    duration_value: int = 0,
    duration_unit: str = DEFAULT_DURATION_UNIT,
    promo_code: str = "",
    email: str = "",
    payment_method: str = "",
    status: str = "created",
    payment_id: str | None = None,
    payment_url: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    public_id = "ord_" + secrets.token_hex(8)
    now = utcnow()
    key = (idempotency_key or "").strip() or None
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO orders
                (public_id, user_id, kind, plan_id, host_id, key_id, months,
                 duration_value, duration_unit, amount, discount, total,
                 promo_code, payment_method, status, payment_id, idempotency_key,
                 payment_url, email, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                public_id, user_id, kind, plan_id, host_id, key_id, int(months),
                max(0, int(duration_value)), duration_unit,
                round(float(amount), 2), round(float(discount), 2), round(float(total), 2),
                promo_code or "", payment_method or "", status, payment_id, key,
                payment_url, email or "", now, now,
            ),
        )
        order_id = int(cur.lastrowid)
    return get_order(order_id) or {}


def get_order(order_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute(
                """
                SELECT o.*, u.email AS user_email, u.username AS user_username, u.name AS user_name,
                       p.name AS plan_name, h.name AS host_name, h.flag,
                       h.server_label
                FROM orders o
                JOIN users u ON u.id = o.user_id
                LEFT JOIN plans p ON p.id = o.plan_id
                LEFT JOIN hosts h ON h.id = o.host_id
                WHERE o.id = ?
                """,
                (order_id,),
            )
        )


def get_order_by_public_id(public_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT id FROM orders WHERE public_id = ?", (public_id,)).fetchone()
    return get_order(int(row["id"])) if row else None


def get_order_by_payment_id(payment_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT id FROM orders WHERE payment_id = ?", (payment_id,)).fetchone()
    return get_order(int(row["id"])) if row else None


def get_order_by_idempotency_key(key: str) -> dict[str, Any] | None:
    key = (key or "").strip()
    if not key:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM orders WHERE idempotency_key = ?", (key,)
        ).fetchone()
    return get_order(int(row["id"])) if row else None


def update_order(order_id: int, **fields: Any) -> bool:
    allowed = {
        "status", "payment_method", "payment_id", "payment_url", "payment_qr",
        "payment_token", "error",
        "paid_at", "completed_at", "referral_paid", "email", "discount", "total",
        "balance_credited", "key_id", "amount", "subscription_code",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    updates["updated_at"] = utcnow()
    sets = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        cur = conn.execute(f"UPDATE orders SET {sets} WHERE id = ?", [*updates.values(), order_id])
        return cur.rowcount > 0


def mark_order_paid(order_id: int, payment_id: str | None = None, method: str | None = None) -> bool:
    now = utcnow()
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE orders
            SET status = 'paid',
                paid_at = COALESCE(paid_at, ?),
                updated_at = ?,
                payment_id = COALESCE(?, payment_id),
                payment_method = COALESCE(?, payment_method),
                error = NULL
            WHERE id = ? AND status IN ('created', 'awaiting_payment', 'awaiting_confirmation', 'cancelled')
            """,
            (now, now, payment_id, method, order_id),
        )
        return cur.rowcount > 0


def claim_order(order_id: int) -> bool:
    now = utcnow()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE orders SET status = 'provisioning', updated_at = ? "
            "WHERE id = ? AND status IN ('paid', 'failed')",
            (now, order_id),
        )
        return cur.rowcount > 0


def complete_order(order_id: int) -> None:
    now = utcnow()
    with connect() as conn:
        conn.execute(
            "UPDATE orders SET status = 'completed', completed_at = ?, updated_at = ?, error = NULL "
            "WHERE id = ? AND status IN ('created', 'paid', 'provisioning')",
            (now, now, order_id),
        )


def fail_order(order_id: int, error: str) -> None:
    now = utcnow()
    with connect() as conn:
        conn.execute(
            "UPDATE orders SET status = 'failed', error = ?, updated_at = ? "
            "WHERE id = ? AND status NOT IN ('completed', 'cancelled')",
            (str(error)[:500], now, order_id),
        )


def cancel_order(order_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE orders SET status = 'cancelled', updated_at = ? "
            "WHERE id = ? AND status IN ('created', 'awaiting_payment', 'awaiting_confirmation')",
            (utcnow(), order_id),
        )
        return cur.rowcount > 0


def has_completed_purchase(user_id: int) -> bool:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM orders
            WHERE user_id = ? AND kind = 'purchase'
              AND status = 'completed' AND total > 0
            LIMIT 1
            """,
            (int(user_id),),
        ).fetchone()
    return row is not None


def has_paid_purchase(user_id: int) -> bool:
    """Была ли у пользователя оплаченная покупка (включая ещё не выданную)."""
    with connect() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM orders
            WHERE user_id = ? AND kind = 'purchase'
              AND status IN ('paid', 'provisioning', 'completed')
              AND total > 0
            LIMIT 1
            """,
            (int(user_id),),
        ).fetchone()
    return row is not None


def has_non_trial_key(user_id: int) -> bool:
    """Есть ли у пользователя подписка, выданная не в рамках пробного периода."""
    with connect() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM vpn_keys
            WHERE user_id = ?
              AND COALESCE(is_trial, 0) = 0
              AND COALESCE(title, '') <> 'Пробный период'
            LIMIT 1
            """,
            (int(user_id),),
        ).fetchone()
    return row is not None


def acquire_key_renewal_lock(key_id: int, ttl_seconds: int = 180) -> bool:
    """Атомарно берёт кратковременную блокировку продления ключа.

    Блокировка хранится в БД, поэтому работает и между потоками, и между
    процессами. Если процесс упал, блокировка истекает сама через TTL.
    """
    now = utcnow()
    until = (
        datetime.now(timezone.utc) + timedelta(seconds=max(10, int(ttl_seconds)))
    ).isoformat(timespec="seconds")
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE vpn_keys SET renewal_lock_until = ?
            WHERE id = ? AND (renewal_lock_until IS NULL OR renewal_lock_until < ?)
            """,
            (until, int(key_id), now),
        )
        return cur.rowcount > 0


def release_key_renewal_lock(key_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE vpn_keys SET renewal_lock_until = NULL WHERE id = ?",
            (int(key_id),),
        )


def user_orders(user_id: int, limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT o.*, p.name AS plan_name, h.name AS host_name, h.flag
                FROM orders o
                LEFT JOIN plans p ON p.id = o.plan_id
                LEFT JOIN hosts h ON h.id = o.host_id
                WHERE o.user_id = ?
                ORDER BY o.id DESC LIMIT ?
                """,
                (user_id, limit),
            )
        )


def list_orders(status: str = "", q: str = "", page: int = 1, per_page: int = 30):
    page = max(1, int(page or 1))
    per_page = min(100, max(5, int(per_page or 30)))
    offset = (page - 1) * per_page
    clauses, params = [], []
    if status:
        clauses.append("o.status = ?")
        params.append(status)
    if q.strip():
        raw_q = q.strip()
        like = f"%{raw_q}%"
        # Номер заказа хранится как ord_<hex>, а в email клиента попадает без
        # подчёркивания (ord<hex>). Ищем по обоим вариантам, чтобы вставка
        # идентификатора из email находила заказ.
        compact_like = f"%{raw_q.replace('_', '')}%"
        clauses.append(
            "(o.public_id LIKE ? OR REPLACE(o.public_id, '_', '') LIKE ? "
            "OR o.subscription_code LIKE ? "
            "OR u.email LIKE ? OR u.username LIKE ? OR u.name LIKE ? "
            "OR EXISTS (SELECT 1 FROM vpn_keys kx WHERE kx.id = o.key_id AND ("
            "kx.email LIKE ? "
            "OR UPPER('KZ-' || SUBSTR(COALESCE(kx.sub_token, ''), 1, 6)) LIKE ? "
            "OR printf('KZ-%06d', kx.id) LIKE ?)))"
        )
        params.extend([like, compact_like, like, like, like, like, like, like, like])
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect() as conn:
        total = int(
            conn.execute(
                f"SELECT COUNT(*) FROM orders o JOIN users u ON u.id = o.user_id {where}",
                params,
            ).fetchone()[0]
        )
        rows = _rows(
            conn.execute(
                f"""
                SELECT o.*, u.email AS user_email, u.username AS user_username, u.name AS user_name,
                       p.name AS plan_name, h.name AS host_name, h.flag,
                       COALESCE(
                         NULLIF(o.subscription_code, ''),
                         CASE
                           WHEN k.id IS NULL THEN ''
                           WHEN LENGTH(COALESCE(k.sub_token, '')) >= 6
                             THEN 'KZ-' || UPPER(SUBSTR(k.sub_token, 1, 6))
                           ELSE printf('KZ-%06d', k.id)
                         END
                       ) AS effective_subscription_code
                FROM orders o JOIN users u ON u.id = o.user_id
                LEFT JOIN plans p ON p.id = o.plan_id
                LEFT JOIN hosts h ON h.id = o.host_id
                LEFT JOIN vpn_keys k ON k.id = o.key_id
                {where}
                ORDER BY o.id DESC LIMIT ? OFFSET ?
                """,
                [*params, per_page, offset],
            )
        )
    for row in rows:
        row["subscription_code"] = (
            row.pop("effective_subscription_code", "") or row.get("subscription_code") or ""
        )
    return rows, total


def record_transaction(
    *,
    payment_id: str,
    user_id: int,
    order_id: int | None,
    kind: str,
    amount: float,
    method: str,
    status: str = "paid",
    currency: str = "RUB",
    meta: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO transactions
                (payment_id, user_id, order_id, kind, amount, currency, method, status, meta, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(payment_id) DO UPDATE SET
                status = excluded.status, amount = excluded.amount, method = excluded.method
            """,
            (payment_id, user_id, order_id, kind, round(float(amount), 2),
             currency, method, status, meta, utcnow()),
        )


def credit_topup(order_id: int) -> bool:
    """Идемпотентно зачисляет пополнение на баланс. True — зачислено сейчас."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT user_id, total, balance_credited FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if not row or int(row["balance_credited"]):
            return False
        conn.execute("UPDATE orders SET balance_credited = 1 WHERE id = ?", (order_id,))
        conn.execute(
            "UPDATE users SET balance = balance + ? WHERE id = ?",
            (round(float(row["total"]), 2), int(row["user_id"])),
        )
        return True


def user_transactions(user_id: int, limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                "SELECT * FROM transactions WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            )
        )


def list_transactions(page: int = 1, per_page: int = 40):
    page = max(1, int(page or 1))
    offset = (page - 1) * per_page
    with connect() as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])
        rows = _rows(
            conn.execute(
                """
                SELECT t.*, u.email AS user_email
                FROM transactions t JOIN users u ON u.id = t.user_id
                ORDER BY t.id DESC LIMIT ? OFFSET ?
                """,
                (per_page, offset),
            )
        )
    return rows, total


# ---------------------------------------------------------------------------
# Промокоды
# ---------------------------------------------------------------------------

def create_promo(
    code: str,
    kind: str,
    value: float,
    max_uses: int | None,
    per_user: int,
    valid_until: str | None,
    comment: str = "",
) -> bool:
    try:
        with connect() as conn:
            conn.execute(
                """
                INSERT INTO promo_codes (code, kind, value, max_uses, per_user,
                                         valid_until, comment, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (code.strip().upper(), kind, round(float(value), 2), max_uses,
                 max(1, int(per_user)), valid_until, comment.strip(), utcnow()),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def list_promos() -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM promo_usages pu WHERE pu.promo_id = p.id) AS usages
                FROM promo_codes p ORDER BY p.id DESC
                """
            )
        )


def get_promo(code: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute("SELECT * FROM promo_codes WHERE code = ? COLLATE NOCASE", (code.strip(),))
        )


def toggle_promo(promo_id: int, active: bool) -> None:
    with connect() as conn:
        conn.execute("UPDATE promo_codes SET active = ? WHERE id = ?", (1 if active else 0, promo_id))


def delete_promo(promo_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM promo_codes WHERE id = ?", (promo_id,))


def pending_promo_orders(promo_code: str, user_id: int | None = None) -> int:
    """Количество ещё не завершённых заказов с этим промокодом."""
    code = (promo_code or "").strip().lower()
    if not code:
        return 0
    sql = (
        "SELECT COUNT(*) FROM orders WHERE lower(promo_code) = ? "
        "AND status IN ('created', 'awaiting_payment', 'awaiting_confirmation', 'paid', 'provisioning')"
    )
    params: list[Any] = [code]
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(int(user_id))
    with connect() as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def has_open_purchase_order(user_id: int) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM orders WHERE user_id = ? AND kind = 'purchase' "
            "AND status IN ('created', 'awaiting_payment', 'awaiting_confirmation', 'paid', 'provisioning') "
            "LIMIT 1",
            (int(user_id),),
        ).fetchone()
    return row is not None


def check_promo(code: str, user_id: int, amount: float) -> tuple[dict[str, Any] | None, float, str]:
    """Возвращает (promo, discount, error)."""
    code = (code or "").strip()
    if not code:
        return None, 0.0, ""
    promo = get_promo(code)
    if not promo:
        return None, 0.0, "Промокод не найден"
    if not promo.get("active"):
        return None, 0.0, "Промокод больше не действует"
    if promo.get("valid_until") and str(promo["valid_until"]) < utcnow():
        return None, 0.0, "Срок действия промокода истёк"
    pending_total = pending_promo_orders(code)
    if (
        promo.get("max_uses") is not None
        and int(promo["used_count"]) + pending_total >= int(promo["max_uses"])
    ):
        return None, 0.0, "Лимит использований промокода исчерпан"
    with connect() as conn:
        used = int(
            conn.execute(
                "SELECT COUNT(*) FROM promo_usages WHERE promo_id = ? AND user_id = ?",
                (promo["id"], user_id),
            ).fetchone()[0]
        )
    used += pending_promo_orders(code, user_id)
    if used >= int(promo.get("per_user") or 1):
        return None, 0.0, "Вы уже использовали этот промокод"
    if promo["kind"] == "percent":
        discount = amount * float(promo["value"]) / 100.0
    else:
        discount = float(promo["value"])
    discount = round(max(0.0, min(discount, amount)), 2)
    return promo, discount, ""


def redeem_promo(promo_id: int, user_id: int, order_id: int) -> None:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute(
            "SELECT 1 FROM promo_usages WHERE promo_id = ? AND order_id = ?",
            (promo_id, order_id),
        ).fetchone()
        if exists:
            return
        conn.execute(
            "INSERT INTO promo_usages (promo_id, user_id, order_id, created_at) VALUES (?, ?, ?, ?)",
            (promo_id, user_id, order_id, utcnow()),
        )
        conn.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE id = ?", (promo_id,))
        row = conn.execute(
            "SELECT max_uses, used_count FROM promo_codes WHERE id = ?", (promo_id,)
        ).fetchone()
        if row and row["max_uses"] is not None and int(row["used_count"]) >= int(row["max_uses"]):
            conn.execute("UPDATE promo_codes SET active = 0 WHERE id = ?", (promo_id,))


# ---------------------------------------------------------------------------
# Статистика
# ---------------------------------------------------------------------------

def admin_stats() -> dict[str, Any]:
    now = utcnow()
    today = datetime.now(timezone.utc).date().isoformat()
    month_start = datetime.now(timezone.utc).replace(day=1).date().isoformat()
    with connect() as conn:
        def scalar(sql: str, params: Iterable[Any] = ()) -> float:
            row = conn.execute(sql, tuple(params)).fetchone()
            return float(row[0] or 0) if row else 0.0

        return {
            "users": int(scalar("SELECT COUNT(*) FROM users")),
            "users_today": int(scalar("SELECT COUNT(*) FROM users WHERE created_at LIKE ?", (f"{today}%",))),
            "keys": int(scalar("SELECT COUNT(*) FROM vpn_keys")),
            "active_keys": int(scalar("SELECT COUNT(*) FROM vpn_keys WHERE expiry_at > ?", (now,))),
            "orders": int(scalar("SELECT COUNT(*) FROM orders")),
            "orders_today": int(scalar("SELECT COUNT(*) FROM orders WHERE created_at LIKE ?", (f"{today}%",))),
            "revenue": scalar(
                "SELECT COALESCE(SUM(total), 0) FROM orders "
                "WHERE status = 'completed' AND ("
                "kind = 'topup' OR (kind = 'purchase' AND COALESCE(payment_method, '') != 'balance')"
                ")"
            ),
            "revenue_today": scalar(
                "SELECT COALESCE(SUM(total), 0) FROM orders "
                "WHERE status = 'completed' AND completed_at LIKE ? AND ("
                "kind = 'topup' OR (kind = 'purchase' AND COALESCE(payment_method, '') != 'balance')"
                ")",
                (f"{today}%",),
            ),
            "revenue_month": scalar(
                "SELECT COALESCE(SUM(total), 0) FROM orders "
                "WHERE status = 'completed' AND completed_at >= ? AND ("
                "kind = 'topup' OR (kind = 'purchase' AND COALESCE(payment_method, '') != 'balance')"
                ")",
                (month_start,),
            ),
            "topups": scalar(
                "SELECT COALESCE(SUM(total), 0) FROM orders WHERE kind = 'topup' AND status = 'completed'"
            ),
            "refunds": scalar("SELECT COALESCE(SUM(total), 0) FROM orders WHERE status = 'cancelled'"),
            "pending_orders": int(
                scalar(
                    "SELECT COUNT(*) FROM orders WHERE status IN "
                    "('created','awaiting_payment','awaiting_confirmation','paid','provisioning')"
                )
            ),
            "failed_orders": int(scalar("SELECT COUNT(*) FROM orders WHERE status = 'failed'")),
            "open_tickets": int(scalar("SELECT COUNT(*) FROM tickets WHERE status = 'open'")),
        }


def revenue_series(days: int = 30) -> list[dict[str, Any]]:
    start = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
    with connect() as conn:
        rows = _rows(
            conn.execute(
                """
                SELECT substr(COALESCE(completed_at, created_at), 1, 10) AS day,
                       COUNT(*) AS orders, COALESCE(SUM(total), 0) AS amount
                FROM orders
                WHERE status = 'completed'
                  AND (kind = 'topup' OR (kind = 'purchase' AND COALESCE(payment_method, '') != 'balance'))
                  AND substr(COALESCE(completed_at, created_at), 1, 10) >= ?
                GROUP BY day ORDER BY day
                """,
                (start,),
            )
        )
    by_day = {row["day"]: row for row in rows}
    series = []
    for i in range(days):
        day = (datetime.now(timezone.utc).date() - timedelta(days=days - 1 - i)).isoformat()
        item = by_day.get(day)
        series.append(
            {
                "day": day,
                "orders": int(item["orders"]) if item else 0,
                "amount": float(item["amount"]) if item else 0.0,
            }
        )
    return series


def recent_orders(limit: int = 10) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT o.*, u.email AS user_email, p.name AS plan_name,
                       h.name AS host_name, h.flag
                FROM orders o JOIN users u ON u.id = o.user_id
                LEFT JOIN plans p ON p.id = o.plan_id
                LEFT JOIN hosts h ON h.id = o.host_id
                ORDER BY o.id DESC LIMIT ?
                """,
                (limit,),
            )
        )


# ---------------------------------------------------------------------------
# Поддержка
# ---------------------------------------------------------------------------

def active_ticket_for_user(user_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute(
                "SELECT * FROM tickets WHERE user_id = ? AND status <> 'closed' "
                "ORDER BY id DESC LIMIT 1",
                (user_id,),
            )
        )


def create_ticket(user_id: int, subject: str, body: str) -> int | None:
    if active_ticket_for_user(user_id):
        return None
    now = utcnow()
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO tickets (user_id, subject, status, created_at, updated_at) "
                "VALUES (?, ?, 'open', ?, ?)",
                (user_id, subject.strip()[:200], now, now),
            )
            ticket_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO ticket_messages (ticket_id, user_id, is_admin, body, created_at) "
                "VALUES (?, ?, 0, ?, ?)",
                (ticket_id, user_id, body.strip()[:5000], now),
            )
            return ticket_id
    except sqlite3.IntegrityError:
        return None


def get_ticket(ticket_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _one(
            conn.execute(
                """
                SELECT t.*, u.email AS user_email, u.username AS user_username, u.name AS user_name
                FROM tickets t JOIN users u ON u.id = t.user_id
                WHERE t.id = ?
                """,
                (ticket_id,),
            )
        )


def ticket_messages(ticket_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT m.*, u.email AS user_email, u.username AS user_username, u.name AS user_name
                FROM ticket_messages m JOIN users u ON u.id = m.user_id
                WHERE m.ticket_id = ? ORDER BY m.id
                """,
                (ticket_id,),
            )
        )


def add_ticket_message(ticket_id: int, user_id: int, body: str, is_admin: bool) -> None:
    now = utcnow()
    with connect() as conn:
        conn.execute(
            "INSERT INTO ticket_messages (ticket_id, user_id, is_admin, body, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (ticket_id, user_id, 1 if is_admin else 0, body.strip()[:5000], now),
        )
        conn.execute(
            "UPDATE tickets SET updated_at = ?, "
            "status = CASE "
            "WHEN ? = 1 AND status <> 'closed' THEN 'answered' "
            "WHEN ? = 0 AND status <> 'closed' THEN 'open' "
            "ELSE status END "
            "WHERE id = ?",
            (now, 1 if is_admin else 0, 1 if is_admin else 0, ticket_id),
        )


def set_ticket_status(ticket_id: int, status: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE tickets SET status = ?, updated_at = ? WHERE id = ?",
            (status, utcnow(), ticket_id),
        )


def user_tickets(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        return _rows(
            conn.execute(
                """
                SELECT t.*, (SELECT COUNT(*) FROM ticket_messages m WHERE m.ticket_id = t.id) AS messages
                FROM tickets t WHERE t.user_id = ? ORDER BY t.id DESC
                """,
                (user_id,),
            )
        )


def list_tickets(status: str = "", page: int = 1, per_page: int = 30):
    page = max(1, int(page or 1))
    offset = (page - 1) * per_page
    where, params = "", []
    if status:
        where = "WHERE t.status = ?"
        params = [status]
    with connect() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM tickets t {where}", params).fetchone()[0]
        )
        rows = _rows(
            conn.execute(
                f"""
                SELECT t.*, u.email AS user_email, u.username AS user_username, u.name AS user_name,
                       (SELECT COUNT(*) FROM ticket_messages m WHERE m.ticket_id = t.id) AS messages
                FROM tickets t JOIN users u ON u.id = t.user_id
                {where}
                ORDER BY t.id DESC LIMIT ? OFFSET ?
                """,
                [*params, per_page, offset],
            )
        )
    return rows, total
