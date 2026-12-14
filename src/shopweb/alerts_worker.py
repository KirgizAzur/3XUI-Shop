"""Фоновый мониторинг проблем: зависшие заказы и недоступные серверы."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from . import db, notifications, xui
from .config import CLEANUP_ENABLED

logger = logging.getLogger(__name__)
_started = False
_lock = threading.Lock()
STATUS_LABELS = {
    "awaiting_payment": "ожидает оплаты",
    "awaiting_confirmation": "ожидает подтверждения",
    "paid": "оплачен, но не выдан",
    "provisioning": "зависла выдача подписки",
}


def check_stuck_orders(now: datetime | None = None) -> int:
    current = now or datetime.now(timezone.utc)
    cutoff = (current - timedelta(hours=1)).isoformat(timespec="seconds")
    sent = 0
    for order in db.stale_orders(cutoff):
        status = str(order.get("status") or "")
        if status not in STATUS_LABELS:
            continue
        if notifications.notify_admin_problem(
            "stuck_order",
            "Зависший заказ",
            f"Заказ {order.get('public_id')}\n"
            f"Статус: {STATUS_LABELS[status]}\n"
            f"Пользователь: {order.get('user_username') or order.get('user_email') or order.get('user_id')}\n"
            f"Сумма: {order.get('total')} ₽",
            dedupe_key=f"stuck_order:{order['id']}:{status}",
            cooldown_seconds=21600,
            link_path=f"/admin/orders/{order['id']}",
        ):
            sent += 1
    return sent


def check_hosts() -> int:
    sent = 0
    for host in db.list_hosts(active_only=True, decrypt_token=True):
        try:
            result = xui.test_connection(host)
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        if result.get("ok"):
            continue
        if notifications.notify_admin_problem(
            "host_down",
            "Сервер недоступен",
            f"Сервер: {host.get('name') or host.get('id')}\n"
            f"Адрес: {host.get('panel_url') or '—'}\n"
            f"Ошибка: {result.get('error') or 'нет ответа'}",
            dedupe_key=f"host_down:{host['id']}",
            cooldown_seconds=3600,
            link_path="/admin/hosts",
        ):
            sent += 1
    return sent


def run_once() -> dict[str, int]:
    return {
        "stuck_orders": check_stuck_orders(),
        "hosts": check_hosts(),
    }


def _loop() -> None:
    while True:
        try:
            run_once()
        except Exception:
            logger.exception("Ошибка фонового мониторинга проблем")
        time.sleep(300)


def start() -> None:
    if not CLEANUP_ENABLED:
        return
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="admin-alerts", daemon=True).start()
