"""Админ-панель: управление сайтом, тарифами, заказами и пользователями."""

from __future__ import annotations

import csv
import io
import logging
import math
import os
import secrets
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from .. import analytics as analytics_service
from .. import (
    auth,
    connect_guide,
    db,
    media,
    notifications,
    payments,
    provisioning,
    subscription_extras,
    telegram_bot,
    updater,
    xui,
)
from .. import backup as backup_service
from ..auth import admin_required
from ..durations import add_duration, normalize_duration
from ..utils import fmt_money, safe_next, subscription_code

bp = Blueprint("admin", __name__, url_prefix="/admin")
logger = logging.getLogger(__name__)

BOOLEAN_SETTINGS = {
    "registration_enabled", "maintenance_mode", "balance_enabled", "manual_enabled",
    "yookassa_enabled", "yookassa_receipts", "cryptobot_enabled", "heleket_enabled",
    "platega_enabled", "referrals_enabled", "telegram_login_enabled",
    "telegram_notifications_enabled", "smtp_tls", "smtp_ssl",
    "trial_enabled", "trial_require_telegram",
    "referral_invitee_discount_enabled", "backup_telegram_enabled",
}

GENERAL_KEYS = [
    "brand_name", "brand_subtitle", "site_title", "brand_tagline", "brand_domain", "support_email", "support_telegram",
    "announcement", "timezone", "registration_enabled", "maintenance_mode", "theme", "theme_color",
    "smtp_host", "smtp_port", "smtp_user", "smtp_password", "smtp_from",
    "smtp_tls", "smtp_ssl", "reset_link_ttl_minutes",
]
TELEGRAM_KEYS = [
    "telegram_login_enabled", "telegram_bot_username", "telegram_bot_token",
    "telegram_notifications_enabled", "telegram_admin_user_id",
]
PAYMENT_KEYS = [
    "balance_enabled", "manual_enabled", "manual_details", "yookassa_enabled",
    "yookassa_shop_id", "yookassa_secret_key", "yookassa_receipts", "cryptobot_enabled",
    "cryptobot_token", "heleket_enabled", "heleket_merchant_id", "heleket_api_key",
    "platega_enabled", "platega_merchant_id", "platega_api_key", "usdt_rub_rate",
]
CONTENT_KEYS = ["hero_title", "hero_subtitle", "terms_text", "privacy_text", "connect_intro"]
REFERRAL_KEYS = [
    "referrals_enabled", "referral_percent",
    "referral_tier1_count", "referral_tier1_percent",
    "referral_tier2_count", "referral_tier2_percent",
    "referral_tier3_count", "referral_tier3_percent",
    "referral_invitee_discount_enabled",
    "referral_invitee_discount_percent",
    "referral_invitee_tier1_count", "referral_invitee_tier1_percent",
    "referral_invitee_tier2_count", "referral_invitee_tier2_percent",
    "referral_invitee_tier3_count", "referral_invitee_tier3_percent",
]
TRIAL_KEYS = [
    "trial_enabled", "trial_host_id", "trial_duration_value", "trial_duration_unit",
    "trial_traffic_gb", "trial_device_limit", "trial_device_limit_type",
    "trial_require_telegram",
]
BACKUP_KEYS = ["backup_telegram_enabled", "backup_interval_value", "backup_interval_unit"]
SECRET_KEYS = {
    "yookassa_secret_key", "cryptobot_token", "heleket_api_key", "platega_api_key",
    "telegram_bot_token", "smtp_password",
}


@bp.before_request
@admin_required
def guard():
    return None


def _admin_nav() -> list[dict]:
    return [
        {"endpoint": "admin.dashboard", "label": "Обзор", "icon": "grid"},
        {"endpoint": "admin.analytics", "label": "Аналитика", "icon": "grid"},
        {"endpoint": "admin.orders", "label": "Заказы", "icon": "receipt"},
        {"endpoint": "admin.users", "label": "Пользователи", "icon": "users"},
        {"endpoint": "admin.keys", "label": "Подписки", "icon": "key"},
        {"endpoint": "admin.hosts", "label": "Серверы", "icon": "server"},
        {"endpoint": "admin.plans", "label": "Тарифы", "icon": "tag"},
        {"endpoint": "admin.promos", "label": "Промокоды", "icon": "gift"},
        {"endpoint": "admin.tickets", "label": "Поддержка", "icon": "chat"},
        {"endpoint": "admin.settings", "label": "Настройки", "icon": "settings"},
    ]


def _limit_type_for_key(key: dict) -> str:
    direct = key.get("device_limit_type")
    if direct in {"ip", "hwid"}:
        return direct
    plan = db.get_plan(int(key["plan_id"])) if key.get("plan_id") else None
    limit_type = (plan or {}).get("device_limit_type")
    return limit_type if limit_type in {"ip", "hwid"} else "ip"


# ---------------------------------------------------------------------------
# Обзор
# ---------------------------------------------------------------------------

@bp.get("/")
def dashboard():
    stats = db.admin_stats()
    series = db.revenue_series(30)
    orders = db.recent_orders(8)
    hosts = db.list_hosts(active_only=False)
    plans = db.list_plans(active_only=False)
    configured_payments = any(
        db.get_setting(key) == "1"
        for key in ("yookassa_enabled", "cryptobot_enabled", "heleket_enabled", "platega_enabled")
    )
    steps = [
        {"done": bool(hosts), "title": "Подключите сервер 3x-ui",
         "text": "Укажите URL панели, API-токен и ID inbound'ов.", "url": url_for("admin.hosts")},
        {"done": bool(plans), "title": "Создайте тарифы",
         "text": "Добавьте цены и сроки для каждого сервера.", "url": url_for("admin.plans")},
        {"done": configured_payments or db.get_setting("manual_enabled") == "1",
         "title": "Настройте оплату",
         "text": "Подключите ЮKassa, CryptoBot или включите ручной перевод.", "url": url_for("admin.settings", tab="payments")},
    ]
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        series=series,
        orders=orders,
        hosts=hosts,
        plans=plans,
        steps=steps,
        nav=_admin_nav(),
        active="admin.dashboard",
    )


@bp.get("/analytics")
def analytics():
    period = request.args.get("period", 30, type=int)
    if period not in {7, 30, 90}:
        period = 30
    stats = analytics_service.build_analytics(period)
    return render_template(
        "admin/analytics.html",
        stats=stats,
        period=period,
        nav=_admin_nav(),
        active="admin.analytics",
    )


# ---------------------------------------------------------------------------
# Пользователи
# ---------------------------------------------------------------------------

@bp.get("/users")
def users():
    q = (request.args.get("q") or "").strip()
    page = request.args.get("page", 1, type=int)
    items, total = db.list_users(q, page)
    pages = max(1, (total + 24) // 25)
    return render_template(
        "admin/users.html", users=items, total=total, page=page, pages=pages, q=q,
        nav=_admin_nav(), active="admin.users",
    )


@bp.get("/users/<int:user_id>")
def user_detail(user_id: int):
    user = db.get_user(user_id)
    if not user:
        abort(404)
    keys = db.user_keys(user_id)
    orders = db.user_orders(user_id, 30)
    tickets = db.user_tickets(user_id)
    plans = db.list_plans(active_only=True)
    return render_template(
        "admin/user_detail.html", target=user, keys=keys, orders=orders,
        tickets=tickets, plans=plans, grant_token=secrets.token_urlsafe(24),
        nav=_admin_nav(), active="admin.users",
    )


@bp.post("/users/<int:user_id>/balance")
def user_balance(user_id: int):
    user = db.get_user(user_id)
    if not user:
        abort(404)
    try:
        amount = round(float((request.form.get("amount") or "0").replace(",", ".")), 2)
    except ValueError:
        amount = 0
    comment = (request.form.get("comment") or "").strip()[:200]
    if not math.isfinite(amount) or not amount:
        flash("Укажите сумму", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    new_balance = db.adjust_balance(user_id, amount)
    if new_balance is None:
        flash("Недостаточно средств для списания", "danger")
    else:
        db.record_transaction(
            payment_id=f"adj:{secrets.token_hex(8)}", user_id=user_id, order_id=None,
            kind="adjustment", amount=amount, method="admin", meta=comment,
        )
        flash(f"Баланс изменён на {fmt_money(amount)}. Текущий: {fmt_money(new_balance)}", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.post("/users/<int:user_id>/verify-email")
def user_verify_email(user_id: int):
    user = db.get_user(user_id)
    if not user:
        abort(404)
    db.update_user(user_id, email_verified=1)
    db.delete_email_verifications(user_id, "register")
    flash("E-mail пользователя подтверждён", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.post("/users/<int:user_id>/ban")
def user_ban(user_id: int):
    user = db.get_user(user_id)
    if not user:
        abort(404)
    if int(user["id"]) == int(auth.current_user()["id"]):
        flash("Нельзя заблокировать самого себя", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    db.update_user(user_id, is_banned=0 if user["is_banned"] else 1)
    if not user["is_banned"]:
        db.delete_user_sessions(user_id)
    flash("Пользователь разблокирован" if user["is_banned"] else "Пользователь заблокирован", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.post("/users/<int:user_id>/admin")
def user_admin(user_id: int):
    user = db.get_user(user_id)
    if not user:
        abort(404)
    if user["is_admin"]:
        if int(user["id"]) == int(auth.current_user()["id"]):
            flash("Нельзя снять права с самого себя", "danger")
            return redirect(url_for("admin.user_detail", user_id=user_id))
        db.update_user(user_id, is_admin=0)
        flash("Права администратора сняты", "success")
    else:
        db.update_user(user_id, is_admin=1)
        flash("Пользователь назначен администратором", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.post("/users/<int:user_id>/password")
def user_password(user_id: int):
    if not db.get_user(user_id):
        abort(404)
    password = request.form.get("password") or ""
    problems = auth.password_problems(password)
    if problems:
        for problem in problems:
            flash(problem, "danger")
    else:
        db.update_user(
            user_id, password_hash=auth.hash_password(password),
            password_changed_at=db.utcnow(), has_password=1,
        )
        db.delete_user_sessions(user_id)
        flash("Пароль изменён, все сессии пользователя завершены", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.post("/users/<int:user_id>/logout")
def user_logout(user_id: int):
    db.delete_user_sessions(user_id)
    flash("Сессии пользователя завершены", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.post("/users/<int:user_id>/grant")
def user_grant(user_id: int):
    target = db.get_user(user_id)
    if not target:
        abort(404)
    grant_token = (request.form.get("grant_token") or "").strip()
    if len(grant_token) < 16 or len(grant_token) > 128:
        flash("Форма устарела — обновите страницу и повторите.", "warning")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    idempotency_key = f"grant:{user_id}:{grant_token}"
    existing = db.get_order_by_idempotency_key(idempotency_key)
    if existing:
        flash("Эта выдача уже создана — открываем заказ.", "info")
        return redirect(url_for("admin.order_detail", order_id=int(existing["id"])))
    plan_id = request.form.get("plan_id", type=int)
    plan = db.get_plan(plan_id) if plan_id else None
    if not plan:
        flash("Выберите тариф", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    host = db.get_host(int(plan["host_id"]))
    if not host or not host.get("is_active"):
        flash("Сервер тарифа отключён", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    duration_value = int(plan.get("duration_value") or plan.get("months") or 0)
    duration_unit = plan.get("duration_unit") or "month"
    try:
        order = db.create_order(
            user_id=user_id,
            kind="purchase",
            plan_id=plan_id,
            host_id=int(plan["host_id"]),
            months=int(plan.get("months") or 0),
            duration_value=duration_value,
            duration_unit=duration_unit,
            amount=0,
            discount=0,
            total=0,
            email=target.get("email") or "",
            payment_method="gift",
            status="created",
            idempotency_key=idempotency_key,
        )
    except sqlite3.IntegrityError:
        existing = db.get_order_by_idempotency_key(idempotency_key)
        if existing:
            flash("Эта выдача уже создана — открываем заказ.", "info")
            return redirect(url_for("admin.order_detail", order_id=int(existing["id"])))
        raise
    if not order:
        flash("Не удалось создать заказ на выдачу подписки", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    result = provisioning.queue_fulfillment(int(order["id"]), method="gift")
    if not result.get("ok"):
        db.fail_order(int(order["id"]), result.get("error") or "Не удалось запустить выдачу")
        flash(
            f"Не удалось запустить выдачу подписки: {result.get('error') or 'ошибка'}",
            "danger",
        )
        return redirect(url_for("admin.order_detail", order_id=int(order["id"])))
    flash("Выдача подписки запущена — заказ откроется автоматически.", "success")
    return redirect(url_for("admin.order_detail", order_id=int(order["id"])))


@bp.post("/users/<int:user_id>/delete")
def user_delete(user_id: int):
    target = db.get_user(user_id)
    if not target:
        abort(404)
    if int(target["id"]) == int(auth.current_user()["id"]):
        flash("Нельзя удалить свой собственный аккаунт", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    if request.form.get("confirm") != "yes":
        flash("Подтвердите удаление аккаунта", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    failed_keys: list[str] = []
    for key in db.user_keys(user_id):
        host = db.get_host(int(key["host_id"]))
        try:
            removed = bool(host) and xui.delete_client(
                host, key["email"], key.get("client_uuid") or ""
            )
        except xui.PanelError as exc:
            logger.warning("Не удалось удалить клиента при удалении аккаунта: %s", exc)
            removed = False
        if not removed:
            failed_keys.append(key["email"])
    if failed_keys:
        flash(
            "Не удалось удалить клиентов из панели 3x-ui. Аккаунт не удалён — "
            "попробуйте позже.",
            "danger",
        )
        return redirect(url_for("admin.user_detail", user_id=user_id))

    if db.delete_user_account(user_id):
        flash(f"Аккаунт {target['username'] or target['email']} и все его данные удалены", "success")
    else:
        flash("Не удалось удалить аккаунт", "danger")
    return redirect(url_for("admin.users"))


# ---------------------------------------------------------------------------
# Серверы
# ---------------------------------------------------------------------------

@bp.get("/hosts")
def hosts():
    items = db.list_hosts(active_only=False)
    plans = db.list_plans(active_only=False)
    for host in items:
        host["keys_count"] = len(db.keys_for_host(int(host["id"])))
        host["plans_count"] = sum(1 for plan in plans if int(plan["host_id"]) == int(host["id"]))
    return render_template(
        "admin/hosts.html", hosts=items, nav=_admin_nav(), active="admin.hosts"
    )


@bp.get("/hosts/new")
def host_new():
    return render_template(
        "admin/host_form.html", host=None, nav=_admin_nav(), active="admin.hosts"
    )


@bp.post("/hosts")
def host_create():
    name = (request.form.get("name") or "").strip()
    panel_url = (request.form.get("panel_url") or "").strip()
    api_token = (request.form.get("api_token") or "").strip()
    inbound_ids = (request.form.get("inbound_ids") or "").strip()
    errors = []
    if len(name) < 2:
        errors.append("Укажите название сервера")
    if not panel_url.startswith(("http://", "https://")):
        errors.append("URL панели должен начинаться с http:// или https://")
    if not api_token:
        errors.append("Укажите API-токен панели")
    if not db.parse_inbound_ids(inbound_ids):
        errors.append("Укажите хотя бы один ID inbound")
    if errors:
        for error in errors:
            flash(error, "danger")
        return render_template(
            "admin/host_form.html", host=request.form, nav=_admin_nav(),
            active="admin.hosts",
        ), 400
    try:
        host_id = db.create_host(
            name=name,
            panel_url=panel_url,
            api_token=api_token,
            inbound_ids=inbound_ids,
            subscription_base=(request.form.get("subscription_base") or "").strip(),
            server_label=(request.form.get("server_label") or "").strip(),
            flag=(request.form.get("flag") or "🌍").strip(),
            flow=(request.form.get("flow") or "").strip(),
            is_active=1 if request.form.get("is_active") else 0,
            sort_order=request.form.get("sort_order", type=int) or 0,
            verify_tls=1 if request.form.get("verify_tls") else 0,
        )
    except sqlite3.IntegrityError:
        flash("Сервер с таким названием уже существует", "danger")
        return render_template(
            "admin/host_form.html", host=request.form, nav=_admin_nav(),
            active="admin.hosts",
        ), 409
    flash("Сервер добавлен", "success")
    return redirect(url_for("admin.host_edit", host_id=host_id))


@bp.get("/hosts/<int:host_id>")
def host_edit(host_id: int):
    host = db.get_host(host_id, decrypt_token=False)
    if not host:
        abort(404)
    host["keys_count"] = len(db.keys_for_host(host_id))
    host["plans"] = [p for p in db.list_plans(active_only=False) if int(p["host_id"]) == host_id]
    inbound_rows: list[dict] = []
    inbound_error = ""
    if host:
        try:
            inbound_rows, inbound_error = subscription_extras.admin_inbound_rows(
                db.get_host(host_id) or host
            )
        except Exception:
            inbound_rows, inbound_error = [], "Не удалось загрузить список inbound'ов."
    return render_template(
        "admin/host_form.html",
        host=host,
        nav=_admin_nav(),
        active="admin.hosts",
        inbound_rows=inbound_rows,
        inbound_error=inbound_error,
    )


@bp.post("/hosts/<int:host_id>/inbounds")
def host_inbounds(host_id: int):
    host = db.get_host(host_id, decrypt_token=False)
    if not host:
        abort(404)
    allowed = set(db.parse_inbound_ids(host.get("inbound_ids") or ""))
    items: list[dict] = []
    for raw_id in request.form.getlist("inbound_id"):
        try:
            inbound_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if inbound_id not in allowed:
            continue
        code = subscription_extras.normalize_country_code(
            request.form.get(f"country_code_{inbound_id}") or ""
        )
        name = (request.form.get(f"country_name_{inbound_id}") or "").strip()[:80]
        if not name and code:
            name = subscription_extras.country_name(code)
        try:
            order = int(request.form.get(f"sort_order_{inbound_id}") or 0)
        except (TypeError, ValueError):
            order = 0
        items.append(
            {
                "inbound_id": inbound_id,
                "country_code": code,
                "country_name": name,
                "sort_order": max(0, min(9999, order)),
                "is_visible": 1 if request.form.get(f"is_visible_{inbound_id}") else 0,
            }
        )
    db.save_host_inbound_meta(host_id, items)
    flash("Страны и протоколы inbound'ов сохранены", "success")
    return redirect(url_for("admin.host_edit", host_id=host_id) + "#inbound-settings")


@bp.post("/hosts/<int:host_id>")
def host_update(host_id: int):
    host = db.get_host(host_id)
    if not host:
        abort(404)
    name = (request.form.get("name") or "").strip()
    panel_url = (request.form.get("panel_url") or "").strip()
    api_token = (request.form.get("api_token") or "").strip()
    inbound_ids = (request.form.get("inbound_ids") or "").strip()
    errors = []
    if len(name) < 2:
        errors.append("Укажите название сервера")
    if not panel_url.startswith(("http://", "https://")):
        errors.append("URL панели должен начинаться с http:// или https://")
    if not db.parse_inbound_ids(inbound_ids):
        errors.append("Укажите хотя бы один ID inbound")
    if errors:
        for error in errors:
            flash(error, "danger")
        return redirect(url_for("admin.host_edit", host_id=host_id))
    fields = {
        "name": name,
        "panel_url": panel_url,
        "inbound_ids": inbound_ids,
        "subscription_base": (request.form.get("subscription_base") or "").strip(),
        "server_label": (request.form.get("server_label") or "").strip(),
        "flag": (request.form.get("flag") or "🌍").strip(),
        "flow": (request.form.get("flow") or "").strip(),
        "is_active": 1 if request.form.get("is_active") else 0,
        "sort_order": request.form.get("sort_order", type=int) or 0,
        "verify_tls": 1 if request.form.get("verify_tls") else 0,
    }
    if api_token:
        fields["api_token"] = api_token
    old_inbound_ids = set(db.parse_inbound_ids(host.get("inbound_ids")))
    new_inbound_ids = set(db.parse_inbound_ids(inbound_ids))
    try:
        db.update_host(host_id, **fields)
    except sqlite3.IntegrityError:
        flash("Сервер с таким названием уже существует", "danger")
        return redirect(url_for("admin.host_edit", host_id=host_id))
    flash("Настройки сервера сохранены", "success")
    if old_inbound_ids != new_inbound_ids:
        updated_host = db.get_host(host_id)
        stale_inbounds = sorted(old_inbound_ids - new_inbound_ids)
        added_inbounds = sorted(new_inbound_ids - old_inbound_ids)
        keys = db.keys_for_host(host_id)
        moved = 0
        errors = 0
        for key in keys:
            try:
                result = xui.upsert_client(
                    updated_host,
                    email=key.get("email") or "",
                    expiry_ms=xui.ms_from_iso(
                        str(key["expiry_at"]),
                        unlimited=db.is_unlimited_expiry(key.get("expiry_at")),
                    ),
                    client_uuid=key.get("client_uuid") or "",
                    sub_token=key.get("sub_token") or "",
                    device_limit=int(key.get("device_limit") or 0),
                    device_limit_type=_limit_type_for_key(key),
                    traffic_limit_gb=int(key.get("traffic_limit_gb") or 0),
                )
                if added_inbounds:
                    xui.attach_client_to_inbounds(
                        updated_host,
                        added_inbounds,
                        key.get("email") or "",
                    )
                if stale_inbounds:
                    xui.remove_client_from_inbounds(
                        updated_host,
                        stale_inbounds,
                        result.get("uuid") or key.get("client_uuid") or "",
                        key.get("email") or "",
                    )
                moved += 1
            except Exception:
                errors += 1
                logger.exception(
                    "Не удалось перенести клиента %s в актуальные inbound'ы",
                    key.get("email"),
                )
        if moved or errors:
            message = (
                f"Клиенты обновлены под актуальные inbound'ы: {moved}"
            )
            if errors:
                message += f", ошибок: {errors}"
                flash(message, "warning")
            else:
                flash(message, "success")
    return redirect(url_for("admin.host_edit", host_id=host_id))


@bp.post("/hosts/<int:host_id>/delete")
def host_delete(host_id: int):
    host = db.get_host(host_id)
    if not host:
        abort(404)
    keys = db.keys_for_host(host_id)
    if keys and request.form.get("confirm") != "yes":
        flash("На сервере есть подписки. Подтвердите удаление ещё раз.", "danger")
        return redirect(url_for("admin.host_edit", host_id=host_id))
    clients_removed = 0
    clients_failed = 0
    for key in keys:
        try:
            if xui.delete_client(
                host,
                key.get("email") or "",
                key.get("client_uuid") or "",
            ):
                clients_removed += 1
            else:
                clients_failed += 1
                logger.warning(
                    "Клиент %s не удалён из панели при удалении сервера", key.get("email")
                )
        except Exception:
            clients_failed += 1
            logger.exception(
                "Ошибка удаления клиента %s из панели при удалении сервера",
                key.get("email"),
            )
    db.delete_host(host_id)
    message = (
        f"Сервер удалён. Подписок: {len(keys)}, "
        f"клиентов в 3x-ui удалено: {clients_removed}"
    )
    if clients_failed:
        message += f", не удалось удалить: {clients_failed}"
        flash(message, "warning")
    else:
        flash(message, "success")
    return redirect(url_for("admin.hosts"))


@bp.get("/hosts/<int:host_id>/test")
def host_test(host_id: int):
    host = db.get_host(host_id)
    if not host:
        return jsonify({"ok": False, "error": "Сервер не найден"}), 404
    result = xui.test_connection(host)
    if result.get("ok"):
        ids = set(db.parse_inbound_ids(host.get("inbound_ids")))
        found = {int(item["id"]) for item in result["inbounds"]}
        missing = sorted(ids - found)
        result["missing_inbounds"] = missing
        result["configured_inbounds"] = sorted(ids)
    return jsonify(result)


# ---------------------------------------------------------------------------
# Тарифы
# ---------------------------------------------------------------------------

@bp.get("/plans")
def plans():
    items = db.list_plans(active_only=False)
    hosts = db.list_hosts(active_only=False)
    return render_template(
        "admin/plans.html", plans=items, hosts=hosts, nav=_admin_nav(), active="admin.plans"
    )


def _plan_options_from_form():
    """Список сроков/цен из формы тарифа или None, если форма старая."""
    if "option_value" not in request.form:
        return None
    from .. import pricing

    values = request.form.getlist("option_value")
    units = request.form.getlist("option_unit")
    prices = request.form.getlist("option_price")
    olds = request.form.getlist("option_old_price")
    raw = []
    for index, value in enumerate(values):
        raw.append({
            "value": value,
            "unit": units[index] if index < len(units) else "month",
            "price": prices[index] if index < len(prices) else "",
            "old_price": olds[index] if index < len(olds) else "",
        })
    return pricing.parse_duration_options(raw)


@bp.post("/plans")
def plan_create():
    host_id = request.form.get("host_id", type=int)
    name = (request.form.get("name") or "").strip()
    options = _plan_options_from_form()
    if options is not None and not options:
        flash("Укажите хотя бы один корректный срок и цену", "danger")
        return redirect(url_for("admin.plans"))
    if options and len(options) > 4:
        flash("Можно настроить не более 4 сроков в одном тарифе", "danger")
        return redirect(url_for("admin.plans"))
    if options:
        first = options[0]
        duration_value, duration_unit = normalize_duration(first["value"], first["unit"])
        raw_duration = duration_value
        price = float(first["price"])
        old_price = first["old_price"]
    else:
        raw_duration = request.form.get("duration_value", type=int) or request.form.get("months", type=int) or 0
        duration_value, duration_unit = normalize_duration(
            raw_duration, request.form.get("duration_unit") or "month"
        )
        price = request.form.get("price", type=float)
        old_price = request.form.get("old_price", type=float)
        if old_price is not None and (not math.isfinite(old_price) or old_price <= 0):
            old_price = None
    if not host_id or not db.get_host(host_id):
        flash("Выберите сервер", "danger")
    elif len(name) < 2:
        flash("Укажите название тарифа", "danger")
    elif raw_duration < 1:
        flash("Укажите срок действия тарифа", "danger")
    elif price is None or not math.isfinite(price) or price < 0:
        flash("Укажите корректную цену", "danger")
    else:
        db.create_plan(
            host_id=host_id,
            name=name,
            months=duration_value,
            duration_value=duration_value,
            duration_unit=duration_unit,
            price=price,
            old_price=old_price,
            duration_options=options if options else None,
            features=(request.form.get("features") or "").strip(),
            badge=(request.form.get("badge") or "").strip(),
            is_active=1 if request.form.get("is_active") else 0,
            sort_order=request.form.get("sort_order", type=int) or 0,
            device_limit=max(0, min(1000, request.form.get("device_limit", type=int) or 0)),
            device_limit_type=(
                request.form.get("device_limit_type")
                if request.form.get("device_limit_type") in {"ip", "hwid"}
                else "hwid"
            ),
            traffic_limit_gb=max(
                0, min(1000000, request.form.get("traffic_limit_gb", type=int) or 0)
            ),
            traffic_renewal_mode=(
                request.form.get("traffic_renewal_mode")
                if request.form.get("traffic_renewal_mode") in {"reset", "carry"}
                else "reset"
            ),
            traffic_mode=(
                request.form.get("traffic_mode")
                if request.form.get("traffic_mode") in {"periodic", "total", "fixed"}
                else "periodic"
            ),
            start_on_first_use=1 if request.form.get("start_on_first_use") else 0,
            is_featured=1 if request.form.get("is_featured") else 0,
        )
        flash("Тариф создан", "success")
    return redirect(url_for("admin.plans"))


@bp.post("/plans/<int:plan_id>")
def plan_update(plan_id: int):
    plan = db.get_plan(plan_id)
    if not plan:
        abort(404)
    name = (request.form.get("name") or "").strip()
    options = _plan_options_from_form()
    if options is not None and not options:
        flash("Укажите хотя бы один корректный срок и цену", "danger")
        return redirect(url_for("admin.plans"))
    if options and len(options) > 4:
        flash("Можно настроить не более 4 сроков в одном тарифе", "danger")
        return redirect(url_for("admin.plans"))
    if options:
        first = options[0]
        duration_value, duration_unit = normalize_duration(first["value"], first["unit"])
        raw_duration = duration_value
        price = float(first["price"])
        old_price = first["old_price"]
    else:
        raw_duration = request.form.get("duration_value", type=int) or request.form.get("months", type=int) or 0
        duration_value, duration_unit = normalize_duration(
            raw_duration, request.form.get("duration_unit") or "month"
        )
        price = request.form.get("price", type=float)
        old_price = request.form.get("old_price", type=float)
        if old_price is not None and (not math.isfinite(old_price) or old_price <= 0):
            old_price = None
    if len(name) < 2 or raw_duration < 1 or price is None or not math.isfinite(price) or price < 0:
        flash("Проверьте название, срок и цену", "danger")
    else:
        new_limit_type = (
            request.form.get("device_limit_type")
            if request.form.get("device_limit_type") in {"ip", "hwid"}
            else (
                plan.get("device_limit_type")
                if plan.get("device_limit_type") in {"ip", "hwid"}
                else "hwid"
            )
        )
        raw_renewal_mode = request.form.get("traffic_renewal_mode")
        renewal_mode = (
            raw_renewal_mode
            if raw_renewal_mode in {"reset", "carry"}
            else (
                plan.get("traffic_renewal_mode")
                if plan.get("traffic_renewal_mode") in {"reset", "carry"}
                else "reset"
            )
        )
        raw_traffic_mode = request.form.get("traffic_mode")
        traffic_mode = (
            raw_traffic_mode
            if raw_traffic_mode in {"periodic", "total", "fixed"}
            else (
                plan.get("traffic_mode")
                if plan.get("traffic_mode") in {"periodic", "total", "fixed"}
                else "periodic"
            )
        )
        fields = dict(
            host_id=request.form.get("host_id", type=int) or plan["host_id"],
            name=name,
            duration_value=duration_value,
            duration_unit=duration_unit,
            price=price,
            old_price=old_price,
            features=(request.form.get("features") or "").strip(),
            badge=(request.form.get("badge") or "").strip(),
            is_active=1 if request.form.get("is_active") else 0,
            sort_order=request.form.get("sort_order", type=int) or 0,
            device_limit=max(0, min(1000, request.form.get("device_limit", type=int) or 0)),
            device_limit_type=new_limit_type,
            traffic_limit_gb=max(
                0, min(1000000, request.form.get("traffic_limit_gb", type=int) or 0)
            ),
            traffic_renewal_mode=renewal_mode,
            traffic_mode=traffic_mode,
            start_on_first_use=1 if request.form.get("start_on_first_use") else 0,
            is_featured=1 if request.form.get("is_featured") else 0,
        )
        if options:
            fields["duration_options"] = options
        db.update_plan(plan_id, **fields)
        flash("Тариф обновлён", "success")
        if new_limit_type != (
            plan.get("device_limit_type")
            if plan.get("device_limit_type") in {"ip", "hwid"}
            else "ip"
        ):
            sync = provisioning.sync_plan_device_limit_type(plan_id, new_limit_type)
            if sync["updated"]:
                flash(
                    f"Тип лимита применён к существующим подпискам: {sync['updated']}",
                    "success",
                )
            for error in sync["errors"]:
                flash(f"Не удалось обновить подписку: {error}", "warning")
    return redirect(url_for("admin.plans"))


@bp.post("/plans/<int:plan_id>/delete")
def plan_delete(plan_id: int):
    if not db.get_plan(plan_id):
        abort(404)
    # Не удаляем тариф физически: на нём могут быть действующие подписки.
    # Скрытие сохраняет продление и историю, а из продажи тариф исчезает.
    db.update_plan(plan_id, is_active=0)
    flash("Тариф скрыт из продажи. Существующие подписки сохранены.", "success")
    return redirect(url_for("admin.plans"))


# ---------------------------------------------------------------------------
# Заказы
# ---------------------------------------------------------------------------

@bp.get("/orders")
def orders():
    status = (request.args.get("status") or "").strip()
    q = (request.args.get("q") or "").strip()
    page = request.args.get("page", 1, type=int)
    items, total = db.list_orders(status=status, q=q, page=page)
    pages = max(1, (total + 29) // 30)
    return render_template(
        "admin/orders.html", orders=items, total=total, page=page, pages=pages,
        q=q, status=status, nav=_admin_nav(), active="admin.orders",
    )


@bp.get("/orders/<int:order_id>")
def order_detail(order_id: int):
    order = db.get_order(order_id)
    if not order:
        abort(404)
    key = db.get_key(int(order["key_id"])) if order.get("key_id") else None
    return render_template(
        "admin/order_detail.html",
        order=order,
        key=key,
        subscription_code=(
            order.get("subscription_code")
            or (subscription_code(key.get("sub_token"), key.get("id")) if key else "")
        ),
        nav=_admin_nav(),
        active="admin.orders",
    )


@bp.post("/orders/<int:order_id>/mark-paid")
def order_mark_paid(order_id: int):
    order = db.get_order(order_id)
    if not order:
        abort(404)
    if order["status"] not in {"created", "awaiting_payment", "awaiting_confirmation", "cancelled"}:
        flash("Заказ не ожидает оплаты", "warning")
        return redirect(url_for("admin.order_detail", order_id=order_id))
    result = provisioning.queue_fulfillment(
        order_id,
        payment_id=order.get("payment_id") or f"manual:{order['public_id']}",
        method=order.get("payment_method") or "manual",
    )
    if result.get("ok"):
        if result.get("queued") and not result.get("already"):
            flash("Платёж подтверждён, подписка выдаётся…", "success")
        else:
            flash("Платёж подтверждён, подписка выдана", "success")
    else:
        flash(f"Оплата подтверждена, но выдача не удалась: {result.get('error')}", "warning")
    return redirect(url_for("admin.order_detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/retry")
def order_retry(order_id: int):
    result = provisioning.queue_fulfillment(order_id)
    if result.get("ok"):
        if result.get("queued") and not result.get("already"):
            flash("Выдача подписки запущена…", "success")
        else:
            flash("Подписка успешно выдана", "success")
    else:
        flash(f"Не удалось выдать подписку: {result.get('error')}", "danger")
    return redirect(url_for("admin.order_detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/cancel")
def order_cancel(order_id: int):
    if db.cancel_order(order_id):
        flash("Заказ отменён", "success")
    else:
        flash("Заказ нельзя отменить в текущем статусе", "warning")
    return redirect(url_for("admin.order_detail", order_id=order_id))


# ---------------------------------------------------------------------------
# Подписки
# ---------------------------------------------------------------------------

@bp.get("/keys")
def keys():
    q = (request.args.get("q") or "").strip()
    page = request.args.get("page", 1, type=int)
    items, total = db.all_keys(q, page)
    for item in items:
        item["device_limit_type"] = _limit_type_for_key(item)
    pages = max(1, (total + 29) // 30)
    return render_template(
        "admin/keys.html", keys=items, total=total, page=page, pages=pages, q=q,
        nav=_admin_nav(), active="admin.keys",
    )


@bp.post("/keys/<int:key_id>/limit-type")
def key_limit_type(key_id: int):
    key = db.get_key(key_id)
    if not key:
        abort(404)
    back = safe_next(request.form.get("next"), url_for("admin.keys"))
    limit_type = (request.form.get("device_limit_type") or "").strip()
    if limit_type not in {"ip", "hwid"}:
        flash("Неверный тип лимита", "danger")
        return redirect(back)
    db.update_key(key_id, device_limit_type=limit_type)
    host = db.get_host(int(key["host_id"]))
    if not host:
        flash("Тип лимита сохранён в базе, но сервер подписки не найден", "warning")
        return redirect(back)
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
            traffic_limit_gb=int(key.get("traffic_limit_gb") or 0),
        )
    except xui.PanelError as exc:
        flash(f"Тип лимита сохранён в базе, но панель вернула ошибку: {exc}", "warning")
    else:
        flash(
            f"Лимит подписки переключён на {'HWID' if limit_type == 'hwid' else 'IP'}",
            "success",
        )
    return redirect(back)


@bp.post("/keys/<int:key_id>/expiry")
def key_expiry(key_id: int):
    key = db.get_key(key_id)
    if not key:
        abort(404)
    back = safe_next(request.form.get("next"), url_for("admin.keys"))
    raw = (request.form.get("duration") or "").strip().lower().replace(" ", "")
    unlimited = raw in {"0", "0h", "0d", "0m", "0g"}
    if unlimited:
        new_dt = datetime.fromisoformat(db.UNLIMITED_EXPIRY)
        success_message = "Срок снят — подписка стала бессрочной"
    else:
        units = {"h": "hour", "d": "day", "m": "month", "g": "year"}
        try:
            if raw.isdigit():
                value, unit = int(raw), "day"
            else:
                value, unit = int(raw[:-1]), units[raw[-1]]
            if value <= 0:
                raise ValueError
            new_dt = add_duration(datetime.now(timezone.utc), value, unit)
        except (ValueError, KeyError, OverflowError):
            flash("Укажите срок: 30h, 5d, 1m, 1g или 0 (бессрочно)", "danger")
            return redirect(back)
        success_message = "Срок подписки обновлён в базе и в панели"
    db.update_key(
        key_id,
        expiry_at=new_dt.isoformat(timespec="seconds"),
        pending_activation=0,
        pending_months=0,
        pending_duration_value=0,
    )
    host = db.get_host(int(key["host_id"]))
    try:
        xui.upsert_client(
            host, email=key["email"], expiry_ms=0 if unlimited else int(new_dt.timestamp() * 1000),
            client_uuid=key.get("client_uuid") or "", sub_token=key.get("sub_token") or "",
            device_limit=int(key.get("device_limit") or 0),
            device_limit_type=_limit_type_for_key(key),
        )
        flash(success_message, "success")
    except xui.PanelError as exc:
        flash(f"В базе срок изменён, но панель вернула ошибку: {exc}", "warning")
    return redirect(back)


@bp.post("/keys/<int:key_id>/traffic")
def key_traffic(key_id: int):
    key = db.get_key(key_id)
    if not key:
        abort(404)
    back = safe_next(request.form.get("next"), url_for("admin.keys"))
    raw = (request.form.get("traffic") or "").strip().lower().replace(" ", "")
    try:
        if raw in {"0", "0gb", "0tb"}:
            limit = 0
        elif raw.endswith("tb"):
            limit = int(raw[:-2]) * 1024
        elif raw.endswith("gb"):
            limit = int(raw[:-2])
        elif raw.isdigit():
            limit = int(raw)
        else:
            raise ValueError
        if limit < 0 or limit > 1024 * 1024:
            raise ValueError
    except ValueError:
        flash("Укажите трафик: 1gb, 1tb или 0 (бесконечно)", "danger")
        return redirect(back)
    key_updates: dict[str, object] = {"traffic_limit_gb": limit}
    if key.get("traffic_mode") == "periodic":
        key_updates["traffic_quota_gb"] = limit
    db.update_key(key_id, **key_updates)
    host = db.get_host(int(key["host_id"]))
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
            device_limit_type=_limit_type_for_key(key),
            traffic_limit_gb=limit,
        )
        flash(
            "Трафик обновлён: без ограничений" if limit == 0 else f"Трафик обновлён: {limit} ГБ",
            "success",
        )
    except xui.PanelError as exc:
        flash(f"В базе трафик изменён, но панель вернула ошибку: {exc}", "warning")
    return redirect(back)


@bp.post("/keys/<int:key_id>/delete")
def key_delete(key_id: int):
    key = db.get_key(key_id)
    if not key:
        abort(404)
    back = safe_next(request.form.get("next"), url_for("admin.user_detail", user_id=int(key["user_id"])))
    host = db.get_host(int(key["host_id"]))
    removed = False
    try:
        removed = xui.delete_client(host, key["email"], key.get("client_uuid") or "")
    except xui.PanelError as exc:
        logger.warning("Не удалось удалить клиента из панели: %s", exc)
    db.delete_key(key_id)
    if removed:
        flash("Подписка удалена", "success")
    else:
        flash("Подписка удалена из базы, но клиент в панели 3x-ui не был удалён", "warning")
    return redirect(back)


# ---------------------------------------------------------------------------
# Промокоды
# ---------------------------------------------------------------------------

@bp.get("/promos")
def promos():
    return render_template(
        "admin/promos.html", promos=db.list_promos(), nav=_admin_nav(), active="admin.promos"
    )


@bp.post("/promos")
def promo_create():
    code = (request.form.get("code") or "").strip().upper()
    kind = request.form.get("kind") or "percent"
    try:
        value = float((request.form.get("value") or "0").replace(",", "."))
    except ValueError:
        value = 0
    max_uses = request.form.get("max_uses", type=int)
    per_user = request.form.get("per_user", type=int) or 1
    valid_until_raw = (request.form.get("valid_until") or "").strip()
    valid_until = None
    if valid_until_raw:
        try:
            valid_until = datetime.strptime(valid_until_raw, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59, tzinfo=timezone.utc
            ).isoformat(timespec="seconds")
        except ValueError:
            flash("Некорректная дата окончания", "danger")
            return redirect(url_for("admin.promos"))
    if not code or len(code) > 32:
        flash("Укажите код длиной до 32 символов", "danger")
    elif kind not in {"percent", "amount"}:
        flash("Некорректный тип скидки", "danger")
    elif value <= 0 or not math.isfinite(value) or (kind == "percent" and value > 100):
        flash("Некорректное значение скидки", "danger")
    elif not db.create_promo(code, kind, value, max_uses, per_user, valid_until,
                             (request.form.get("comment") or "").strip()):
        flash("Промокод с таким кодом уже существует", "danger")
    else:
        flash("Промокод создан", "success")
    return redirect(url_for("admin.promos"))


@bp.post("/promos/<int:promo_id>/toggle")
def promo_toggle(promo_id: int):
    promos_list = db.list_promos()
    promo = next((p for p in promos_list if int(p["id"]) == promo_id), None)
    if not promo:
        abort(404)
    db.toggle_promo(promo_id, not bool(promo["active"]))
    flash("Промокод обновлён", "success")
    return redirect(url_for("admin.promos"))


@bp.post("/promos/<int:promo_id>/delete")
def promo_delete(promo_id: int):
    db.delete_promo(promo_id)
    flash("Промокод удалён", "success")
    return redirect(url_for("admin.promos"))


# ---------------------------------------------------------------------------
# Настройки
# ---------------------------------------------------------------------------

@bp.route("/settings", methods=["GET", "POST"])
def settings():
    tab = request.args.get("tab") or "general"
    if request.method == "POST":
        tab = request.form.get("tab") or "general"
        mapping = {
            "general": GENERAL_KEYS,
            "telegram": TELEGRAM_KEYS,
            "payments": PAYMENT_KEYS,
            "content": CONTENT_KEYS,
            "referral": REFERRAL_KEYS,
            "trial": TRIAL_KEYS,
            "backup": BACKUP_KEYS,
        }
        keys = mapping.get(tab, GENERAL_KEYS)
        values: dict[str, str] = {}
        for key in keys:
            if key in BOOLEAN_SETTINGS:
                values[key] = "1" if request.form.get(key) else "0"
            elif key in SECRET_KEYS:
                submitted = (request.form.get(key) or "").strip()
                if submitted:
                    values[key] = submitted
            else:
                values[key] = (request.form.get(key) or "").strip()
        if tab == "general":
            # Старые вкладки и сторонние клиенты не должны затирать новые поля.
            for key in ("brand_subtitle", "site_title"):
                if key not in request.form:
                    values.pop(key, None)
        if tab == "referral":
            for key, default in (
                ("referral_percent", "10"),
                ("referral_tier1_percent", "15"),
                ("referral_tier2_percent", "20"),
                ("referral_tier3_percent", "25"),
                ("referral_invitee_discount_percent", "10"),
                ("referral_invitee_tier1_percent", "15"),
                ("referral_invitee_tier2_percent", "20"),
                ("referral_invitee_tier3_percent", "25"),
            ):
                try:
                    percent = float(values.get(key, default))
                    if not math.isfinite(percent):
                        percent = float(default)
                    percent = max(0.0, min(100.0, percent))
                except ValueError:
                    percent = float(default)
                values[key] = f"{percent:g}"
            for key, default in (
                ("referral_tier1_count", "10"),
                ("referral_tier2_count", "20"),
                ("referral_tier3_count", "30"),
                ("referral_invitee_tier1_count", "10"),
                ("referral_invitee_tier2_count", "20"),
                ("referral_invitee_tier3_count", "30"),
            ):
                try:
                    count = int(values.get(key, default))
                except ValueError:
                    count = int(default)
                values[key] = str(max(0, min(1000000, count)))
        if tab == "telegram":
            values["telegram_bot_username"] = (
                values.get("telegram_bot_username") or ""
            ).strip().lstrip("@")[:64]
            admin_user_id = (values.get("telegram_admin_user_id") or "").strip()
            if admin_user_id:
                admin_user = db.get_user(int(admin_user_id)) if admin_user_id.isdigit() else None
                values["telegram_admin_user_id"] = (
                    str(admin_user["id"]) if admin_user and admin_user.get("is_admin") else ""
                )
            else:
                values["telegram_admin_user_id"] = ""
        if tab == "general":
            old_settings = db.get_settings()
            upload_changes: dict[str, str] = {}
            saved_files: list[str] = []
            try:
                for field, setting, prefix, remove_field in (
                    ("logo_image", "logo_image", "logo", "remove_logo_image"),
                    ("favicon_image", "favicon_image", "favicon", "remove_favicon_image"),
                ):
                    upload = request.files.get(field)
                    if upload and upload.filename:
                        filename = media.save_image(upload, prefix)
                        upload_changes[setting] = filename
                        saved_files.append(filename)
                    elif request.form.get(remove_field):
                        upload_changes[setting] = ""
            except ValueError as exc:
                for filename in saved_files:
                    media.delete_image(filename)
                flash(str(exc), "danger")
                return redirect(url_for("admin.settings", tab="general"))
            values.update(upload_changes)
            values["brand_subtitle"] = (values.get("brand_subtitle") or "")[:80]
            values["site_title"] = (values.get("site_title") or "")[:120]
            values["theme"] = (
                values.get("theme")
                if values.get("theme") in {"dark", "light"}
                else "dark"
            )
            values["theme_color"] = (
                values.get("theme_color")
                if values.get("theme_color") in {"blue", "pink", "green", "orange", "red", "purple"}
                else "blue"
            )
            domain = values.get("brand_domain") or ""
            if "://" in domain:
                domain = domain.split("://", 1)[1]
            values["brand_domain"] = domain.split("/", 1)[0].strip()
            for key, default in (("smtp_port", "587"), ("reset_link_ttl_minutes", "60")):
                try:
                    number = int(values.get(key) or default)
                except ValueError:
                    number = int(default)
                values[key] = str(max(1, min(65535 if key == "smtp_port" else 1440, number)))
        if tab == "payments":
            raw_rate = (values.get("usdt_rub_rate") or "").strip()
            if raw_rate:
                try:
                    rate = float(raw_rate)
                    values["usdt_rub_rate"] = f"{rate:g}" if math.isfinite(rate) and rate > 0 else ""
                except ValueError:
                    values["usdt_rub_rate"] = ""
        if tab == "trial":
            host_id = (values.get("trial_host_id") or "").strip()
            host = db.get_host(int(host_id)) if host_id.isdigit() else None
            values["trial_host_id"] = str(host["id"]) if host else ""
            try:
                duration_value = int(values.get("trial_duration_value") or 3)
            except ValueError:
                duration_value = 3
            duration_value = max(1, min(3650, duration_value))
            duration_unit = values.get("trial_duration_unit") or "day"
            if duration_unit not in {"hour", "day", "month", "year"}:
                duration_unit = "day"
            values["trial_duration_value"] = str(duration_value)
            values["trial_duration_unit"] = duration_unit
            for key, default, maximum in (
                ("trial_traffic_gb", "10", 1000000),
                ("trial_device_limit", "1", 1000),
            ):
                try:
                    number = int(values.get(key) or default)
                except ValueError:
                    number = int(default)
                values[key] = str(max(0, min(maximum, number)))
            limit_type = values.get("trial_device_limit_type") or "ip"
            values["trial_device_limit_type"] = limit_type if limit_type in {"ip", "hwid"} else "ip"
        if tab == "backup":
            try:
                interval = int(values.get("backup_interval_value") or 1)
            except ValueError:
                interval = 1
            interval = max(1, min(3650, interval))
            unit = values.get("backup_interval_unit") or "day"
            if unit not in {"hour", "day"}:
                unit = "day"
            values["backup_interval_value"] = str(interval)
            values["backup_interval_unit"] = unit
            if values.get("backup_telegram_enabled") == "1" and db.get_setting("backup_telegram_enabled") != "1":
                values["backup_last_sent_at"] = db.utcnow()
        if tab == "content":
            apps, app_warnings = connect_guide.apps_from_form(request.form)
            devices, warnings = connect_guide.devices_from_form(request.form, apps=apps)
            values["connect_apps"] = connect_guide.dump_apps(apps)
            values["connect_devices"] = connect_guide.dump_devices(devices)
            for warning in app_warnings + warnings:
                flash(warning, "warning")
        db.set_settings(values)
        if tab == "telegram":
            telegram_bot.ensure_webhook_async()
        if tab == "general":
            for setting, old_name in (
                ("logo_image", old_settings.get("logo_image", "")),
                ("favicon_image", old_settings.get("favicon_image", "")),
            ):
                if setting in upload_changes and upload_changes[setting] != old_name:
                    media.delete_image(old_name)
        flash("Настройки сохранены", "success")
        return redirect(url_for("admin.settings", tab=tab))
    if tab in {"general", "telegram"}:
        admin_users = [
            user for user in db.list_users(per_page=100)[0] if user.get("is_admin")
        ]
    else:
        admin_users = []
    connect_apps = connect_guide.load_apps(
        db.get_setting("connect_apps"),
        db.get_setting("connect_devices"),
        pad=True,
    )
    connect_devices = connect_guide.load_devices(
        db.get_setting("connect_devices"), apps=connect_apps, pad_apps=True
    )
    return render_template(
        "admin/settings.html", tab=tab, nav=_admin_nav(), active="admin.settings",
        payment_methods=payments.available_methods(db.get_settings(), {"balance": 100}),
        admin_users=admin_users,
        trial_hosts=db.list_hosts(active_only=False) if tab == "trial" else [],
        connect_apps=connect_apps,
        connect_devices=connect_devices,
    )


# ---------------------------------------------------------------------------
# Поддержка
# ---------------------------------------------------------------------------

@bp.get("/tickets")
def tickets():
    status = (request.args.get("status") or "").strip()
    page = request.args.get("page", 1, type=int)
    items, total = db.list_tickets(status=status, page=page)
    pages = max(1, (total + 29) // 30)
    return render_template(
        "admin/tickets.html", tickets=items, total=total, page=page, pages=pages,
        status=status, nav=_admin_nav(), active="admin.tickets",
    )


@bp.get("/tickets/<int:ticket_id>")
def ticket_detail(ticket_id: int):
    ticket = db.get_ticket(ticket_id)
    if not ticket:
        abort(404)
    return render_template(
        "admin/ticket_detail.html", ticket=ticket,
        messages=db.ticket_messages(ticket_id), nav=_admin_nav(), active="admin.tickets",
    )


@bp.post("/tickets/<int:ticket_id>/reply")
def ticket_reply(ticket_id: int):
    ticket = db.get_ticket(ticket_id)
    if not ticket:
        abort(404)
    body = (request.form.get("body") or "").strip()
    if len(body) < 2:
        flash("Введите сообщение", "danger")
    else:
        db.add_ticket_message(ticket_id, int(auth.current_user()["id"]), body, is_admin=True)
        notifications.notify_support_reply(ticket, body)
        flash("Ответ отправлен", "success")
    return redirect(url_for("admin.ticket_detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/status")
def ticket_status(ticket_id: int):
    status = request.form.get("status") or "closed"
    if status not in {"open", "answered", "closed"}:
        status = "closed"
    db.set_ticket_status(ticket_id, status)
    flash("Статус обращения обновлён", "success")
    return redirect(url_for("admin.ticket_detail", ticket_id=ticket_id))


# ---------------------------------------------------------------------------
# Бэкап и экспорт
# ---------------------------------------------------------------------------

@bp.get("/backup")
def backup():
    path = backup_service.create_archive()
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    response = send_file(
        path, as_attachment=True, download_name=f"shop-backup-{stamp}.zip"
    )
    response.call_on_close(lambda: os.path.exists(path) and os.remove(path))
    return response


@bp.post("/restore")
def restore():
    upload = request.files.get("database")
    if not upload or not upload.filename:
        flash("Выберите файл бэкапа", "danger")
        return redirect(url_for("admin.dashboard"))
    filename = upload.filename.lower()
    suffix = Path(filename).suffix
    if suffix not in {".zip", ".db", ".sqlite", ".sqlite3"}:
        flash("Можно импортировать ZIP-бэкап или файл .db/.sqlite/.sqlite3", "danger")
        return redirect(url_for("admin.dashboard"))

    fd, temp_name = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    temp_path = Path(temp_name)
    prepared_path = None
    backup_path = None
    try:
        upload.save(temp_path)
        if suffix == ".zip":
            prepared_path = backup_service.prepare_archive(temp_path)
            restore_source = prepared_path
        else:
            restore_source = temp_path
        backup_path = db.restore_database_file(restore_source)
        db.init_db()
    except ValueError as exc:
        flash(f"Бэкап не импортирован: {exc}", "danger")
    except Exception:
        logger.exception("Не удалось импортировать бэкап")
        flash("Не удалось импортировать бэкап. Текущая база не изменена.", "danger")
    else:
        auth.logout_user()
        flash(
            "Бэкап импортирован. Войдите заново. "
            f"Резервная копия текущей базы: {backup_path.name}",
            "success",
        )
        return redirect(url_for("auth.login"))
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        if prepared_path is not None:
            import shutil

            shutil.rmtree(prepared_path.parent, ignore_errors=True)
    return redirect(url_for("admin.dashboard"))


def _csv_safe(value: object) -> object:
    """Не даёт Excel/LibreOffice исполнять пользовательские значения как формулы."""
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@"}:
        return "'" + value
    return value


@bp.get("/export/users.csv")
def export_users():
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, email, username, name, telegram_username, balance, "
            "is_admin, is_banned, created_at FROM users ORDER BY id"
        ).fetchall()
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([
        "id", "email", "username", "name", "telegram", "balance",
        "is_admin", "is_banned", "created_at",
    ])
    for user in rows:
        writer.writerow([
            _csv_safe(user["id"]), _csv_safe(user["email"]), _csv_safe(user["username"] or ""),
            _csv_safe(user["name"] or ""), _csv_safe(user["telegram_username"] or ""),
            _csv_safe(user["balance"] or 0), 1 if user["is_admin"] else 0,
            1 if user["is_banned"] else 0, _csv_safe(user["created_at"] or ""),
        ])
    data = io.BytesIO(buffer.getvalue().encode("utf-8-sig"))
    return send_file(data, as_attachment=True, download_name="users.csv", mimetype="text/csv")


# ---------------------------------------------------------------------------
# Обновление панели
# ---------------------------------------------------------------------------

def _update_back_target() -> str:
    return safe_next(request.form.get("next"), url_for("admin.dashboard"))


@bp.get("/updates/status")
def updates_status():
    response = jsonify(updater.status_payload())
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/updates/run")
def updates_run():
    user = auth.current_user()
    target = _update_back_target()
    if not auth.rate_limit(f"update-run:{int(user['id'])}", 3, 300):
        flash("Слишком частые запросы обновления. Подождите несколько минут.", "warning")
        return redirect(target)
    info = updater.check_for_update()
    if not info.get("ok"):
        flash(info.get("error") or "Не удалось проверить обновления.", "danger")
        return redirect(target)
    if not info.get("available"):
        flash("Установлена последняя версия — обновление не требуется.", "success")
        return redirect(target)
    if not updater.is_configured():
        flash(
            "Автообновление не подключено на хосте. Установите службу shop-updater — "
            "подробности в README, раздел «Автообновление».",
            "danger",
        )
        return redirect(target)
    try:
        request_id = updater.write_request(user, info["latest"]["sha"])
    except updater.UpdateError as exc:
        flash(str(exc), "warning")
        return redirect(target)
    flash("Обновление запущено. Панель перезапустится автоматически.", "success")
    sep = "&" if "?" in target else "?"
    return redirect(f"{target}{sep}update_requested={request_id}")
