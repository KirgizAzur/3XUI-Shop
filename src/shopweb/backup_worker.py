"""Фоновая отправка автоматических бэкапов администраторам в Telegram."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import backup, db, notifications

logger = logging.getLogger(__name__)
_started = False
_lock = threading.Lock()


def _interval_seconds(settings: dict[str, str]) -> int:
    try:
        value = max(1, int(settings.get("backup_interval_value") or 1))
    except (TypeError, ValueError):
        value = 1
    unit = settings.get("backup_interval_unit") or "day"
    if unit == "hour":
        return value * 3600
    return value * 86400


def _last_sent(settings: dict[str, str]) -> datetime | None:
    raw = (settings.get("backup_last_sent_at") or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def run_due() -> dict[str, int | str]:
    settings = db.get_settings()
    if settings.get("backup_telegram_enabled") != "1":
        return {"sent": 0, "reason": "disabled"}
    if settings.get("telegram_notifications_enabled") != "1":
        return {"sent": 0, "reason": "telegram_disabled"}
    if not (settings.get("telegram_bot_token") or "").strip():
        return {"sent": 0, "reason": "no_token"}
    last = _last_sent(settings)
    now = datetime.now(timezone.utc)
    if last is not None and (now - last).total_seconds() < _interval_seconds(settings):
        return {"sent": 0, "reason": "not_due"}
    path = Path()
    try:
        path = backup.create_archive(include_secret=True)
        stamp = now.strftime("%Y-%m-%d %H:%M UTC")
        sent = notifications.send_admin_document(
            str(path),
            f"shop-backup-{now.strftime('%Y%m%d-%H%M')}.zip",
            f"🗄 <b>Автоматический бэкап магазина</b>\n{stamp}\n\n"
            "Архив самодостаточный: внутри база и ключ шифрования SHOP_SECRET_KEY. "
            "Для восстановления загрузите этот ZIP в админке — больше ничего не нужно.\n"
            "⚠️ Храните архив как пароль: в нём все данные и ключ магазина.",
        )
        db.set_setting("backup_last_sent_at", now.isoformat(timespec="seconds"))
        logger.info("Автобэкап отправлен администраторам: %s доставок", sent)
        return {"sent": sent, "reason": "ok"}
    except Exception as exc:
        logger.exception("Не удалось отправить автоматический бэкап")
        notifications.notify_admin_problem(
            "backup_failed",
            "Ошибка автоматического бэкапа",
            f"Бэкап не создан или не отправлен: {exc}",
            dedupe_key="backup_failed",
            cooldown_seconds=21600,
        )
        db.set_setting("backup_last_sent_at", now.isoformat(timespec="seconds"))
        return {"sent": 0, "reason": "error"}
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _loop() -> None:
    while True:
        try:
            run_due()
        except Exception:
            logger.exception("Ошибка фоновой отправки бэкапов")
        time.sleep(60)


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="telegram-backup", daemon=True).start()
