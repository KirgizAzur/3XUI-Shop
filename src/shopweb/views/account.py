"""Личный кабинет: подписки, покупки, баланс, рефералы, поддержка."""

from __future__ import annotations

import hashlib
import hmac
import io
import ipaddress
import logging
import math
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

import qrcode
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .. import (
    auth,
    config,
    connect_guide,
    db,
    email_service,
    email_verification,
    notifications,
    payments,
    pricing,
    provisioning,
    subscription_extras,
    xui,
)
from ..auth import login_required
from ..utils import (
    build_subscription_url,
    fmt_money,
    normalize_email,
    normalize_username,
    status_label,
    valid_email,
    valid_username,
)

bp = Blueprint("account", __name__, url_prefix="/account")
logger = logging.getLogger(__name__)

MIN_TOPUP = 1.0
MAX_TOPUP = 100000.0
MIN_TRANSFER = 1.0
MAX_TRANSFER = 100000.0
APP_OPEN_SALT = "shopweb-app-open"
APP_OPEN_MAX_AGE = 3600


def _app_open_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.secret_key, salt=APP_OPEN_SALT)


def _app_open_url(key_id: int, app_index: int) -> str:
    token = _app_open_serializer().dumps(
        {"key": int(key_id), "app": int(app_index)}
    )
    return f"{_base_url()}{url_for('account.app_open', token=token)}"
PAYMENT_WINDOW = timedelta(hours=2)
PAYMENT_TIMEOUT_ERROR = "Время оплаты истекло. Создайте новый заказ."


def _payment_deadline(order: dict) -> datetime | None:
    if order.get("payment_method") == "manual":
        return None
    try:
        created = datetime.fromisoformat(
            str(order.get("created_at") or "").replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return created + PAYMENT_WINDOW


def _expire_stale_order(order: dict | None) -> dict | None:
    if not order or order.get("status") not in {"created", "awaiting_payment"}:
        return order
    deadline = _payment_deadline(order)
    if not deadline or datetime.now(timezone.utc) < deadline:
        return order
    db.cancel_order(int(order["id"]))
    return db.get_order_by_public_id(order["public_id"]) or order


def _base_url() -> str:
    return (config.PUBLIC_URL or request.url_root).rstrip("/")


def _owned_key(key_id: int, user: dict) -> dict:
    key = db.get_key(key_id)
    if not key:
        abort(404)
    if int(key["user_id"]) != int(user["id"]) and not user.get("is_admin"):
        abort(403)
    return key


def _checkout_methods(user: dict, settings: dict, *, topup: bool = False) -> list[dict]:
    methods = payments.available_methods(settings, user)
    if topup:
        methods = [m for m in methods if m["id"] != "balance"]
    return methods


def _invitee_discount(user: dict, amount: float) -> tuple[float, float]:
    """Возвращает (процент, сумма) скидки приглашённому на первую покупку."""
    settings = db.get_settings()
    if settings.get("referrals_enabled") != "1":
        return 0.0, 0.0
    if settings.get("referral_invitee_discount_enabled") != "1":
        return 0.0, 0.0
    referrer_id = user.get("referred_by")
    if not referrer_id:
        return 0.0, 0.0
    if db.has_completed_purchase(int(user["id"])) or db.has_open_purchase_order(
        int(user["id"])
    ):
        return 0.0, 0.0
    try:
        percent = max(
            0.0,
            min(100.0, float(settings.get("referral_invitee_discount_percent") or 0)),
        )
    except (TypeError, ValueError):
        percent = 0.0
    referral_count = db.count_referrals(int(referrer_id))
    tiers: list[tuple[int, float]] = []
    for index in (1, 2, 3):
        try:
            threshold = int(settings.get(f"referral_invitee_tier{index}_count") or 0)
            tier_percent = max(
                0.0,
                min(
                    100.0,
                    float(settings.get(f"referral_invitee_tier{index}_percent") or 0),
                ),
            )
        except (TypeError, ValueError):
            continue
        if threshold > 0 and tier_percent > 0:
            tiers.append((threshold, tier_percent))
    for threshold, tier_percent in sorted(tiers):
        if referral_count >= threshold:
            percent = tier_percent
    if percent <= 0 or amount <= 0:
        return 0.0, 0.0
    return percent, round(min(amount, amount * percent / 100.0), 2)


def _create_order_with_payment(
    *,
    user: dict,
    kind: str,
    amount: float,
    discount: float,
    total: float,
    method: str,
    plan: dict | None = None,
    key: dict | None = None,
    months: int = 0,
    duration_value: int = 0,
    duration_unit: str = "month",
    promo_code: str = "",
    email: str = "",
    idempotency_key: str | None = None,
) -> tuple[dict | None, str | None]:
    """Создаёт заказ и платёж. Возвращает (order, redirect_url/ошибка)."""
    order = db.create_order(
        user_id=int(user["id"]),
        kind=kind,
        amount=amount,
        discount=discount,
        total=total,
        plan_id=int(plan["id"]) if plan else None,
        host_id=int(plan["host_id"]) if plan else (int(key["host_id"]) if key else None),
        key_id=int(key["id"]) if key else None,
        months=months,
        duration_value=duration_value,
        duration_unit=duration_unit,
        promo_code=promo_code,
        email=email,
        payment_method=method,
        status="created",
        idempotency_key=idempotency_key,
    )
    if not order:
        return None, "Не удалось создать заказ"

    if total <= 0:
        db.mark_order_paid(
            int(order["id"]),
            payment_id=f"free:{order['public_id']}",
            method="free",
        )
        queued = provisioning.queue_fulfillment(int(order["id"]), method="free")
        if not queued.get("ok"):
            db.fail_order(int(order["id"]), queued.get("error") or "Ошибка выдачи")
            return db.get_order(int(order["id"])), queued.get("error") or "Ошибка выдачи подписки"
        return db.get_order(int(order["id"])), None

    if method == "balance":
        new_balance = db.adjust_balance(int(user["id"]), -total)
        if new_balance is None:
            db.cancel_order(int(order["id"]))
            return None, "На балансе недостаточно средств"
        db.mark_order_paid(int(order["id"]), payment_id=f"balance:{order['public_id']}", method="balance")
        try:
            queued = provisioning.queue_fulfillment(
                int(order["id"]), method="balance", refund_on_failure=True
            )
        except Exception as exc:  # noqa: BLE001 - возвращаем баланс при сбое постановки
            logger.exception("Ошибка постановки заказа %s в очередь выдачи", order["public_id"])
            db.adjust_balance(int(user["id"]), total)
            db.fail_order(int(order["id"]), str(exc))
            return db.get_order(int(order["id"])), "Ошибка выдачи подписки"
        if not queued.get("ok"):
            db.adjust_balance(int(user["id"]), total)
            db.fail_order(int(order["id"]), queued.get("error") or "Ошибка выдачи")
            return db.get_order(int(order["id"])), queued.get("error") or "Ошибка выдачи подписки"
        return db.get_order(int(order["id"])), None

    try:
        result = payments.create_payment(order, method, db.get_settings(), _base_url())
    except payments.PaymentError as exc:
        db.cancel_order(int(order["id"]))
        return None, str(exc)
    order = db.get_order(int(order["id"]))
    return order, result.get("payment_url")


@bp.get("/")
@login_required
def dashboard():
    user = auth.current_user()
    keys = db.user_keys(int(user["id"]))
    active = [k for k in keys if k["is_active"]]
    all_orders = db.user_orders(int(user["id"]), limit=500)
    orders = all_orders[:6]
    nearest = min(active, key=lambda k: k["expiry_at"]) if active else None
    settings = db.get_settings()
    methods = _checkout_methods(user, settings)
    referral_percent = _referral_percent_for_count(
        db.count_referrals(int(user["id"])), settings
    )
    spent = sum(
        float(o["total"]) for o in all_orders
        if o["kind"] == "purchase" and o["status"] == "completed"
    )
    return render_template(
        "account/dashboard.html",
        user=user,
        keys=keys,
        active_keys=active,
        nearest=nearest,
        orders=orders,
        methods=methods,
        spent=spent,
        referral_percent=referral_percent,
        topup_min=MIN_TOPUP,
    )


def _key_usage(
    key: dict,
    host: dict,
    *,
    include_devices_list: bool = False,
    with_traffic: bool = False,
) -> tuple[float | None, int | None, list[dict]]:
    traffic_used_gb = None
    devices_used = None
    device_ips: list[dict] = []
    if with_traffic or key.get("traffic_limit_gb"):
        try:
            traffic_used_gb = round(xui.traffic_used(host, key["email"]) / (1024 ** 3), 2)
        except xui.PanelError:
            pass
    if include_devices_list:
        try:
            ips = xui.client_ips(host, key["email"])
            if ips is not None:
                device_ips = ips
                devices_used = len(device_ips)
            elif key.get("device_limit"):
                devices_used = xui.device_count(host, key["email"])
        except xui.PanelError:
            pass
    elif key.get("device_limit"):
        try:
            devices_used = xui.device_count(host, key["email"])
        except xui.PanelError:
            pass
    return traffic_used_gb, devices_used, device_ips


@bp.get("/subscriptions")
@login_required
def subscriptions():
    user = auth.current_user()
    keys = db.user_keys(int(user["id"]))
    hosts = {host["id"]: host for host in db.list_hosts(active_only=False, decrypt_token=False)}
    plans = {plan["id"]: plan for plan in db.list_plans(active_only=False)}
    for key in keys:
        host = hosts.get(int(key["host_id"])) or {}
        key["link"] = build_subscription_url(host, key.get("sub_token") or "", key.get("client_uuid") or "")
        limit_type = key.get("device_limit_type")
        if limit_type not in {"ip", "hwid"}:
            limit_type = (plans.get(int(key.get("plan_id") or 0)) or {}).get(
                "device_limit_type"
            )
        if limit_type not in {"ip", "hwid"} and key.get("title") == "Пробный период":
            limit_type = db.get_setting("trial_device_limit_type")
        limit_type = limit_type if limit_type in {"ip", "hwid"} else "ip"
        key["limit_type"] = limit_type
        if key.get("traffic_limit_gb") or key.get("device_limit"):
            panel_host = db.get_host(int(key["host_id"]))
            if panel_host:
                key["traffic_used_gb"], key["devices_used"], _ = _key_usage(key, panel_host)
                if limit_type == "hwid":
                    try:
                        loaded_hwids = xui.client_hwids(panel_host, key["email"])
                    except xui.PanelError:
                        loaded_hwids = None
                    if loaded_hwids is not None:
                        key["devices_used"] = len(loaded_hwids)
        key["time_percent"] = (
            0
            if key.get("is_unlimited") or key.get("is_pending")
            else 100 - int(key.get("progress") or 0)
        )
        if key.get("traffic_limit_gb") and key.get("traffic_used_gb") is not None:
            key["traffic_percent"] = min(
                100,
                max(
                    0,
                    round(
                        float(key["traffic_used_gb"])
                        / float(key["traffic_limit_gb"])
                        * 100
                    ),
                ),
            )
            key["traffic_remaining_gb"] = round(
                max(float(key["traffic_limit_gb"]) - float(key["traffic_used_gb"]), 0),
                2,
            )
        else:
            key["traffic_percent"] = None
            key["traffic_remaining_gb"] = None
        if key.get("device_limit") and key.get("devices_used") is not None:
            key["device_percent"] = min(
                100,
                max(
                    0,
                    round(
                        float(key["devices_used"])
                        / float(key["device_limit"])
                        * 100
                    ),
                ),
            )
        else:
            key["device_percent"] = None
    return render_template(
        "account/subscriptions.html",
        keys=keys,
        user=user,
        trial=provisioning.trial_availability(user),
    )


@bp.post("/trial")
@login_required
def trial_start():
    user = auth.current_user()
    result = provisioning.start_trial(user)
    if result.get("ok"):
        flash("Пробный период активирован", "success")
        return redirect(url_for("account.subscription", key_id=result["key_id"]))
    flash(result.get("error") or "Не удалось получить пробный период", "danger")
    return redirect(url_for("account.subscriptions"))


@bp.get("/subscriptions/<int:key_id>")
@login_required
def subscription(key_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    host = db.get_host(int(key["host_id"]))
    link = build_subscription_url(host, key.get("sub_token") or "", key.get("client_uuid") or "")
    traffic_used_gb, devices_used, device_ips = _key_usage(
        key,
        host,
        include_devices_list=True,
        with_traffic=True,
    )
    traffic_percent = None
    if traffic_used_gb is not None and key.get("traffic_limit_gb"):
        traffic_percent = min(
            100,
            max(0, round(traffic_used_gb / float(key["traffic_limit_gb"]) * 100)),
        )
    guide_devices = connect_guide.public_devices(
        db.get_setting("connect_devices") or "",
        db.get_setting("connect_apps") or "",
    )
    app_buttons: list[dict[str, str]] = []
    if link:
        for index, app in enumerate(
            connect_guide.public_apps(
                db.get_setting("connect_apps") or "",
                db.get_setting("connect_devices") or "",
            ),
            start=1,
        ):
            deep_link = connect_guide.build_deeplink(
                app["deeplink"], link, app["name"]
            )
            if deep_link:
                app_buttons.append(
                    {
                        "name": app["name"],
                        "deep_link": deep_link,
                        "open_url": _app_open_url(int(key["id"]), index),
                    }
                )
    auto_renew_plan = db.get_plan(int(key["plan_id"])) if key.get("plan_id") else None
    limit_type = key.get("device_limit_type")
    if limit_type not in {"ip", "hwid"}:
        limit_type = (
            (auto_renew_plan or {}).get("device_limit_type")
            if (auto_renew_plan or {}).get("device_limit_type") in {"ip", "hwid"}
            else None
        )
    if limit_type is None and key.get("title") == "Пробный период":
        trial_type = db.get_setting("trial_device_limit_type")
        limit_type = trial_type if trial_type in {"ip", "hwid"} else "ip"
    limit_type = limit_type or "ip"
    hwids: list[dict] = []
    if limit_type == "hwid" and host:
        try:
            loaded_hwids = xui.client_hwids(host, key["email"])
        except xui.PanelError:
            loaded_hwids = None
        if loaded_hwids is not None:
            hwids = loaded_hwids
            devices_used = len(hwids)
    extended = subscription_extras.extended_connection(host, key) if link and host else None
    return render_template(
        "account/subscription.html",
        key=key,
        host=host,
        link=link,
        extended=extended,
        traffic_used_gb=traffic_used_gb,
        devices_used=devices_used,
        device_ips=device_ips,
        hwids=hwids,
        traffic_percent=traffic_percent,
        traffic_reset_at=provisioning.next_traffic_reset_at(key),
        user=user,
        is_owner=int(key["user_id"]) == int(user["id"]),
        guide_devices=guide_devices,
        guide_intro=(db.get_setting("connect_intro") or "").strip(),
        app_buttons=app_buttons,
        auto_renew_plan=auto_renew_plan,
        device_limit_type=limit_type,
    )


@bp.get("/app/open/<token>")
def app_open(token: str):
    """Открывает нативное приложение по deep link через внешний браузер.

    Нужен для Telegram Mini App: iOS/Android WebView не всегда передают
    custom scheme напрямую, поэтому Mini App сначала открывает этот HTTPS-адрес
    во внешнем браузере, а уже он передаёт ссылку приложению.
    """
    error = None
    app = None
    deep_link = ""
    key = None
    try:
        payload = _app_open_serializer().loads(token, max_age=APP_OPEN_MAX_AGE)
        if not isinstance(payload, dict):
            raise BadSignature("bad payload")
        key = db.get_key(int(payload.get("key") or 0))
        if not key:
            abort(404)
        apps = connect_guide.public_apps(
            db.get_setting("connect_apps") or "",
            db.get_setting("connect_devices") or "",
        )
        app_index = int(payload.get("app") or 0) - 1
        if app_index < 0 or app_index >= len(apps):
            error = "Приложение больше не настроено."
        else:
            app = apps[app_index]
            host = db.get_host(int(key["host_id"]))
            if not host:
                error = "Сервер подписки не найден."
            else:
                link = build_subscription_url(
                    host,
                    key.get("sub_token") or "",
                    key.get("client_uuid") or "",
                )
                deep_link = connect_guide.build_deeplink(
                    app["deeplink"], link, app["name"]
                )
                if not deep_link:
                    error = "Не удалось собрать ссылку для приложения."
    except SignatureExpired:
        error = "Ссылка устарела. Вернитесь в кабинет и нажмите кнопку ещё раз."
    except BadSignature:
        abort(404)
    except (TypeError, ValueError):
        abort(404)
    if error:
        return render_template(
            "account/app_open.html", key=key, app=app, deep_link="", error=error
        ), 410
    return render_template(
        "account/app_open.html", key=key, app=app, deep_link=deep_link, error=None
    )


@bp.post("/subscriptions/<int:key_id>/auto-renew")
@login_required
def subscription_auto_renew(key_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    if key.get("is_trial") or str(key.get("title") or "") == "Пробный период":
        flash("Пробный период нельзя продлить. Выберите тариф и оформите подписку.", "warning")
        return redirect(url_for("public.tariffs"))
    enabled = request.form.get("auto_renew") == "1"
    if enabled:
        if key.get("is_pending"):
            flash("Автопродление станет доступно после активации подписки", "warning")
            return redirect(url_for("account.subscription", key_id=key_id))
        if key.get("is_unlimited"):
            flash("У бессрочной подписки нечего продлевать", "warning")
            return redirect(url_for("account.subscription", key_id=key_id))
        plan = db.get_plan(int(key["plan_id"])) if key.get("plan_id") else None
        if not plan:
            flash("Для этой подписки не найден тариф — автопродление недоступно", "danger")
            return redirect(url_for("account.subscription", key_id=key_id))
        if not plan.get("is_active") or not plan.get("host_active"):
            flash("Тариф или сервер отключён — автопродление недоступно", "danger")
            return redirect(url_for("account.subscription", key_id=key_id))
    db.set_auto_renew(key_id, enabled)
    flash(
        "Автопродление включено: спишем средства за 24 часа до окончания"
        if enabled
        else "Автопродление отключено",
        "success",
    )
    return redirect(url_for("account.subscription", key_id=key_id))


@bp.post("/subscriptions/<int:key_id>/clear-ips")
@login_required
def subscription_clear_ips(key_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    host = db.get_host(int(key["host_id"]))
    if not host:
        flash("Сервер подписки не найден", "danger")
        return redirect(url_for("account.subscription", key_id=key_id))
    try:
        xui.clear_client_ips(host, key["email"])
    except xui.PanelError as exc:
        flash(f"Не удалось сбросить IP-адреса: {exc}", "danger")
    else:
        flash("Журнал IP-адресов сброшен", "success")
    return redirect(url_for("account.subscription", key_id=key_id))


@bp.post("/subscriptions/<int:key_id>/hwids/clear")
@login_required
def subscription_clear_hwids(key_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    host = db.get_host(int(key["host_id"]))
    if not host:
        flash("Сервер подписки не найден", "danger")
        return redirect(url_for("account.subscription", key_id=key_id))
    try:
        xui.clear_client_hwids(host, key["email"])
    except xui.PanelError as exc:
        flash(f"Не удалось отвязать HWID-устройства: {exc}", "danger")
    else:
        flash("Все HWID-устройства отвязаны", "success")
    return redirect(url_for("account.subscription", key_id=key_id))


@bp.post("/subscriptions/<int:key_id>/hwids/<int:device_id>/delete")
@login_required
def subscription_delete_hwid(key_id: int, device_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    host = db.get_host(int(key["host_id"]))
    if not host:
        flash("Сервер подписки не найден", "danger")
        return redirect(url_for("account.subscription", key_id=key_id))
    try:
        xui.delete_client_hwid(host, key["email"], device_id)
    except xui.PanelError as exc:
        flash(f"Не удалось отвязать устройство: {exc}", "danger")
    else:
        flash("Устройство отвязано", "success")
    return redirect(url_for("account.subscription", key_id=key_id))


@bp.get("/subscriptions/<int:key_id>/renew")
@login_required
def subscription_renew(key_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    if int(key["user_id"]) != int(user["id"]):
        flash("Продление чужой подписки доступно только через админ-панель", "danger")
        return redirect(url_for("account.subscriptions"))
    if key.get("is_trial") or str(key.get("title") or "") == "Пробный период":
        flash("Пробный период нельзя продлить. Выберите тариф и оформите подписку.", "warning")
        return redirect(url_for("public.tariffs"))
    plan = db.get_plan(int(key["plan_id"])) if key.get("plan_id") else None
    if (
        not plan
        or int(plan["host_id"]) != int(key["host_id"])
        or not plan.get("host_active")
    ):
        flash("Не удалось определить тариф для продления. Выберите тариф заново.", "warning")
        return redirect(url_for("public.tariffs"))
    return redirect(
        url_for("account.checkout", plan_id=plan["id"], key_id=key["id"])
    )


@bp.get("/subscriptions/<int:key_id>/qr.png")
@login_required
def subscription_qr(key_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    host = db.get_host(int(key["host_id"]))
    link = build_subscription_url(host, key.get("sub_token") or "", key.get("client_uuid") or "")
    if not link:
        abort(404)
    image = qrcode.make(link)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    response = send_file(buffer, mimetype="image/png", max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/subscriptions/<int:key_id>/config-qr/<int:inbound_id>.png")
@login_required
def subscription_config_qr(key_id: int, inbound_id: int):
    user = auth.current_user()
    key = _owned_key(key_id, user)
    host = db.get_host(int(key["host_id"]))
    config = subscription_extras.config_for_inbound(host, key, inbound_id)
    if not config:
        abort(404)
    image = qrcode.make(config.get("qr") or config["uri"])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    response = send_file(buffer, mimetype="image/png", max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/checkout/<int:plan_id>")
@login_required
def checkout(plan_id: int):
    user = auth.current_user()
    plan = db.get_plan(plan_id)
    key = None
    key_id = request.args.get("key_id", type=int)
    if key_id:
        key = _owned_key(key_id, user)
    renewal_of_plan = bool(
        key and key.get("plan_id") and int(key["plan_id"]) == int(plan_id)
    )
    if (
        not plan
        or not plan.get("host_active")
        or (not plan.get("is_active") and not renewal_of_plan)
    ):
        abort(404)
    if key_id:
        if int(key["user_id"]) != int(user["id"]):
            flash("Продление чужой подписки доступно только через админ-панель", "danger")
            return redirect(url_for("account.subscriptions"))
        if key.get("is_trial") or str(key.get("title") or "") == "Пробный период":
            flash("Пробный период нельзя продлить. Выберите тариф и оформите подписку.", "warning")
            return redirect(url_for("public.tariffs"))
        if int(key["host_id"]) != int(plan["host_id"]):
            flash("Продлить можно только подписку того же сервера", "danger")
            return redirect(url_for("account.subscription", key_id=key_id))
        if key.get("plan_id") and int(key["plan_id"]) != int(plan["id"]):
            flash("Продлить можно только текущий тариф подписки", "danger")
            return redirect(url_for("account.subscription", key_id=key_id))
    methods = _checkout_methods(user, db.get_settings())
    selected_index, selected_option = pricing.resolve_price_option(plan, request.args.get("option"))
    selected_price = float(selected_option["price"])
    referral_percent, referral_discount = _invitee_discount(user, selected_price)
    checkout_token = secrets.token_urlsafe(24)
    session["checkout_token"] = checkout_token
    return render_template(
        "account/checkout.html",
        plan=plan,
        key=key,
        price_options=plan.get("price_options") or [selected_option],
        selected_index=selected_index,
        selected_option=selected_option,
        methods=methods,
        user=user,
        promo=request.args.get("promo", ""),
        referral_discount_percent=referral_percent,
        referral_discount_amount=referral_discount,
        checkout_total=round(max(0.0, selected_price - referral_discount), 2),
        checkout_token=checkout_token,
    )


@bp.post("/checkout/<int:plan_id>")
@login_required
def checkout_submit(plan_id: int):
    user = auth.current_user()
    submitted_token = (request.form.get("checkout_token") or "").strip()
    expected_token = session.pop("checkout_token", "")
    if not submitted_token or not expected_token or not hmac.compare_digest(
        submitted_token, expected_token
    ):
        flash("Форма устарела. Проверьте заказ и попробуйте снова.", "warning")
        return redirect(url_for("account.checkout", plan_id=plan_id))
    plan = db.get_plan(plan_id)
    key = None
    key_id = request.form.get("key_id", type=int)
    if key_id:
        key = _owned_key(key_id, user)
    renewal_of_plan = bool(
        key and key.get("plan_id") and int(key["plan_id"]) == int(plan_id)
    )
    if (
        not plan
        or not plan.get("host_active")
        or (not plan.get("is_active") and not renewal_of_plan)
    ):
        abort(404)
    if key_id:
        if int(key["user_id"]) != int(user["id"]):
            flash("Продление чужой подписки доступно только через админ-панель", "danger")
            return redirect(url_for("account.subscriptions"))
        if key.get("is_trial") or str(key.get("title") or "") == "Пробный период":
            flash("Пробный период нельзя продлить. Выберите тариф и оформите подписку.", "warning")
            return redirect(url_for("public.tariffs"))
        if int(key["host_id"]) != int(plan["host_id"]):
            flash("Продлить можно только подписку того же сервера", "danger")
            return redirect(url_for("account.subscription", key_id=key_id))
        if key.get("plan_id") and int(key["plan_id"]) != int(plan["id"]):
            flash("Продлить можно только текущий тариф подписки", "danger")
            return redirect(url_for("account.subscription", key_id=key_id))

    method = (request.form.get("payment_method") or "").strip()
    selected_index, selected_option = pricing.resolve_price_option(plan, request.form.get("option_index"))
    selected_price = float(selected_option["price"])
    checkout_back = url_for(
        "account.checkout", plan_id=plan_id, key_id=key_id or "", option=selected_index
    )
    allowed = {m["id"] for m in _checkout_methods(user, db.get_settings())}
    if method not in allowed:
        flash("Выберите способ оплаты", "danger")
        return redirect(checkout_back)

    email = normalize_email(request.form.get("email") or user["email"])
    if not valid_email(email):
        flash("Укажите корректный e-mail для чека", "danger")
        return redirect(checkout_back)

    idempotency_key = f"checkout:{int(user['id'])}:{submitted_token}"
    existing_order = db.get_order_by_idempotency_key(idempotency_key)
    if existing_order:
        flash("Заказ уже создан — открываем его.", "info")
        return redirect(url_for("account.order", public_id=existing_order["public_id"]))

    amount = round(selected_price, 2)
    _, referral_discount = _invitee_discount(user, amount)
    promo_code = (request.form.get("promo_code") or "").strip()
    promo, discount, promo_error = db.check_promo(promo_code, int(user["id"]), amount)
    if promo_code and promo_error:
        flash(promo_error, "danger")
        return redirect(checkout_back)
    discount = round(min(amount, discount + referral_discount), 2)
    total = round(max(0.0, amount - discount), 2)

    try:
        order, target = _create_order_with_payment(
            user=user,
            kind="purchase",
            amount=amount,
            discount=discount,
            total=total,
            method=method,
            plan=plan,
            key=key,
            months=int(plan["months"]),
            duration_value=int(selected_option["value"]),
            duration_unit=selected_option["unit"],
            promo_code=promo_code if promo else "",
            email=email,
            idempotency_key=idempotency_key,
        )
    except sqlite3.IntegrityError:
        existing_order = db.get_order_by_idempotency_key(idempotency_key)
        if existing_order:
            flash("Заказ уже создан — открываем его.", "info")
            return redirect(url_for("account.order", public_id=existing_order["public_id"]))
        raise
    if not order:
        flash(target or "Не удалось создать заказ", "danger")
        return redirect(checkout_back)

    if method == "balance":
        if order["status"] == "completed":
            flash("Оплата прошла, подписка выдана!", "success")
        elif order["status"] in {"provisioning", "paid"}:
            flash("Оплата прошла, подписка выдаётся…", "success")
        else:
            flash(order.get("error") or target or "Не удалось выдать подписку", "danger")
        return redirect(url_for("account.order", public_id=order["public_id"]))

    if target and target.startswith("http"):
        return redirect(target)
    return redirect(url_for("account.order", public_id=order["public_id"]))


@bp.get("/order/<public_id>")
@login_required
def order(public_id: str):
    user = auth.current_user()
    order = db.get_order_by_public_id(public_id)
    if not order:
        abort(404)
    if int(order["user_id"]) != int(user["id"]) and not user.get("is_admin"):
        abort(403)
    order = _expire_stale_order(order)
    manual_details = ""
    if order["payment_method"] == "manual":
        template = db.get_setting("manual_details", "")
        manual_details = (
            template.replace("{amount}", fmt_money(order["total"]))
            .replace("{order_id}", order["public_id"])
            .replace("{email}", order.get("user_email") or user["email"])
        )
    key = db.get_key(int(order["key_id"])) if order.get("key_id") else None
    return render_template(
        "account/order.html",
        order=order,
        key=key,
        user=user,
        is_owner=int(order["user_id"]) == int(user["id"]),
        manual_details=manual_details,
        payment_deadline=_payment_deadline(order),
    )


@bp.get("/order/<public_id>/qr.png")
@login_required
def order_qr(public_id: str):
    user = auth.current_user()
    order = db.get_order_by_public_id(public_id)
    if not order or (int(order["user_id"]) != int(user["id"]) and not user.get("is_admin")):
        abort(404)
    if not order.get("payment_qr"):
        abort(404)
    image = qrcode.make(order["payment_qr"])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    response = send_file(buffer, mimetype="image/png", max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/order/<public_id>/status")
@login_required
def order_status(public_id: str):
    user = auth.current_user()
    order = db.get_order_by_public_id(public_id)
    if not order or (int(order["user_id"]) != int(user["id"]) and not user.get("is_admin")):
        abort(404)
    order = _expire_stale_order(order)
    return jsonify(
        {
            "status": order["status"],
            "label": status_label(order["status"]),
            "completed": order["status"] == "completed",
            "key_id": order.get("key_id"),
            "key_url": url_for("account.subscription", key_id=order["key_id"]) if order.get("key_id") and order["status"] == "completed" else "",
            "error": order.get("error") or "",
        }
    )


@bp.route("/order/<public_id>/return", methods=["GET", "POST"])
@login_required
def order_return(public_id: str):
    user = auth.current_user()
    order = db.get_order_by_public_id(public_id)
    if not order or (int(order["user_id"]) != int(user["id"]) and not user.get("is_admin")):
        abort(404)
    result = payments.refresh_order(order, db.get_settings())
    if result.get("status") == "completed":
        flash("Оплата получена, подписка выдана!", "success")
    elif result.get("error"):
        flash(result["error"], "warning")
    else:
        flash("Платёж ещё обрабатывается. Обновите страницу через минуту.", "info")
    return redirect(url_for("account.order", public_id=public_id))


@bp.post("/order/<public_id>/check")
@login_required
def order_check(public_id: str):
    user = auth.current_user()
    order = db.get_order_by_public_id(public_id)
    if not order or (int(order["user_id"]) != int(user["id"]) and not user.get("is_admin")):
        abort(404)
    result = payments.refresh_order(order, db.get_settings())
    fresh = db.get_order_by_public_id(public_id) or order
    fresh = _expire_stale_order(fresh)
    if fresh.get("status") == "completed":
        flash("Оплата получена, подписка выдана!", "success")
    elif fresh.get("status") == "cancelled":
        flash(fresh.get("error") or "Заказ отменён", "warning")
    elif result.get("error"):
        flash(result["error"], "warning")
    else:
        flash("Платёж пока не подтверждён. Попробуйте чуть позже.", "info")
    return redirect(url_for("account.order", public_id=public_id))


@bp.post("/order/<public_id>/i-paid")
@login_required
def order_i_paid(public_id: str):
    user = auth.current_user()
    order = db.get_order_by_public_id(public_id)
    if not order or int(order["user_id"]) != int(user["id"]):
        abort(404)
    if order["payment_method"] != "manual" or order["status"] not in {"awaiting_payment", "created"}:
        flash("Этот заказ не требует подтверждения", "info")
        return redirect(url_for("account.order", public_id=public_id))
    db.update_order(int(order["id"]), status="awaiting_confirmation")
    flash("Спасибо! Администратор проверит платёж и выдаст подписку.", "success")
    return redirect(url_for("account.order", public_id=public_id))


@bp.post("/order/<public_id>/cancel")
@login_required
def order_cancel(public_id: str):
    user = auth.current_user()
    order = db.get_order_by_public_id(public_id)
    if not order or int(order["user_id"]) != int(user["id"]):
        abort(404)
    if db.cancel_order(int(order["id"])):
        flash("Заказ отменён", "success")
    else:
        flash("Заказ уже нельзя отменить", "warning")
    return redirect(url_for("account.order", public_id=public_id))


@bp.get("/balance")
@login_required
def balance():
    user = auth.current_user()
    methods = _checkout_methods(user, db.get_settings(), topup=True)
    return render_template(
        "account/balance.html",
        user=user,
        methods=methods,
        recent=db.user_transactions(int(user["id"]), 5),
        topup_min=MIN_TOPUP,
        topup_max=MAX_TOPUP,
        transfer_min=MIN_TRANSFER,
        transfer_max=MAX_TRANSFER,
    )


@bp.post("/balance/transfer")
@login_required
def balance_transfer():
    user = auth.current_user()
    raw_recipient = (request.form.get("recipient") or "").strip()[:120]
    if not raw_recipient:
        flash("Укажите получателя перевода", "danger")
        return redirect(url_for("account.balance"))
    try:
        amount = round(float((request.form.get("amount") or "0").replace(",", ".")), 2)
    except ValueError:
        amount = 0
    if not math.isfinite(amount) or amount < MIN_TRANSFER or amount > MAX_TRANSFER:
        flash(
            f"Сумма перевода — от {fmt_money(MIN_TRANSFER)} до {fmt_money(MAX_TRANSFER)}",
            "danger",
        )
        return redirect(url_for("account.balance"))
    target = db.get_user_by_email(raw_recipient) or db.get_user_by_username(raw_recipient)
    if not target:
        flash("Пользователь с таким e-mail или логином не найден", "danger")
        return redirect(url_for("account.balance"))
    if int(target["id"]) == int(user["id"]):
        flash("Нельзя перевести средства самому себе", "danger")
        return redirect(url_for("account.balance"))
    result = db.transfer_balance(
        int(user["id"]),
        int(target["id"]),
        amount,
        comment=(request.form.get("comment") or "").strip(),
    )
    if not result.get("ok"):
        flash(result.get("error") or "Не удалось выполнить перевод", "danger")
        return redirect(url_for("account.balance"))
    target_label = target.get("username") or target.get("email") or "пользователю"
    if target.get("username") and not target_label.startswith("@"):
        target_label = "@" + target_label
    flash(f"Переведено {fmt_money(amount)} пользователю {target_label}", "success")
    return redirect(url_for("account.balance"))


@bp.post("/balance/topup")
@login_required
def balance_topup():
    user = auth.current_user()
    try:
        amount = round(float((request.form.get("amount") or "0").replace(",", ".")), 2)
    except ValueError:
        amount = 0
    if not math.isfinite(amount) or amount < MIN_TOPUP or amount > MAX_TOPUP:
        flash(f"Сумма пополнения — от {fmt_money(MIN_TOPUP)} до {fmt_money(MAX_TOPUP)}", "danger")
        return redirect(url_for("account.balance"))
    method = (request.form.get("payment_method") or "").strip()
    allowed = {m["id"] for m in _checkout_methods(user, db.get_settings(), topup=True)}
    if method not in allowed:
        flash("Выберите способ оплаты", "danger")
        return redirect(url_for("account.balance"))
    order, target = _create_order_with_payment(
        user=user,
        kind="topup",
        amount=amount,
        discount=0,
        total=amount,
        method=method,
        email=user["email"],
    )
    if not order:
        flash(target or "Не удалось создать заказ", "danger")
        return redirect(url_for("account.balance"))
    if target and target.startswith("http"):
        return redirect(target)
    return redirect(url_for("account.order", public_id=order["public_id"]))


@bp.get("/transactions")
@login_required
def transactions():
    user = auth.current_user()
    items = db.user_transactions(int(user["id"]))
    return render_template("account/transactions.html", items=items, user=user)


def _referral_percent_for_count(count: int, settings: dict) -> float:
    try:
        percent = max(0.0, min(100.0, float(settings.get("referral_percent") or 10)))
    except (TypeError, ValueError):
        percent = 10.0
    tiers: list[tuple[int, float]] = []
    for index in (1, 2, 3):
        try:
            threshold = int(settings.get(f"referral_tier{index}_count") or 0)
            tier_percent = max(
                0.0,
                min(100.0, float(settings.get(f"referral_tier{index}_percent") or 0)),
            )
        except (TypeError, ValueError):
            continue
        if threshold > 0 and tier_percent > 0:
            tiers.append((threshold, tier_percent))
    for threshold, tier_percent in sorted(tiers):
        if count >= threshold:
            percent = tier_percent
    return percent


def _next_tier(count: int, settings: dict, prefix: str) -> dict | None:
    tiers: list[tuple[int, float]] = []
    for index in (1, 2, 3):
        try:
            threshold = int(settings.get(f"{prefix}{index}_count") or 0)
            percent = max(
                0.0,
                min(100.0, float(settings.get(f"{prefix}{index}_percent") or 0)),
            )
        except (TypeError, ValueError):
            continue
        if threshold > 0 and percent > 0:
            tiers.append((threshold, percent))
    for threshold, percent in sorted(tiers):
        if count < threshold:
            return {"count": threshold, "percent": percent}
    return None


def _invitee_percent_for_count(count: int, settings: dict) -> float:
    try:
        percent = max(
            0.0,
            min(100.0, float(settings.get("referral_invitee_discount_percent") or 0)),
        )
    except (TypeError, ValueError):
        percent = 0.0
    tiers: list[tuple[int, float]] = []
    for index in (1, 2, 3):
        try:
            threshold = int(settings.get(f"referral_invitee_tier{index}_count") or 0)
            tier_percent = max(
                0.0,
                min(
                    100.0,
                    float(settings.get(f"referral_invitee_tier{index}_percent") or 0),
                ),
            )
        except (TypeError, ValueError):
            continue
        if threshold > 0 and tier_percent > 0:
            tiers.append((threshold, tier_percent))
    for threshold, tier_percent in sorted(tiers):
        if count >= threshold:
            percent = tier_percent
    return percent


@bp.get("/referrals")
@login_required
def referrals():
    user = auth.current_user()
    items = db.referrals_for(int(user["id"]))
    settings = db.get_settings()
    referral_percent = _referral_percent_for_count(len(items), settings)
    invitee_discount_percent = _invitee_percent_for_count(len(items), settings)
    referral_next_tier = _next_tier(len(items), settings, "referral_tier")
    invitee_next_tier = _next_tier(len(items), settings, "referral_invitee_tier")
    referral_link = url_for("auth.register", ref=user.get("referral_code") or "", _external=True)
    return render_template(
        "account/referrals.html",
        items=items,
        user=user,
        referral_link=referral_link,
        referral_current_percent=referral_percent,
        referral_next_tier=referral_next_tier,
        invitee_discount_percent=invitee_discount_percent,
        invitee_next_tier=invitee_next_tier,
    )


def _browser_label(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if "telegram" in ua:
        browser = "Telegram"
    elif "yabrowser" in ua:
        browser = "Яндекс.Браузер"
    elif "edg/" in ua:
        browser = "Microsoft Edge"
    elif "firefox/" in ua:
        browser = "Firefox"
    elif "opr/" in ua or "opera" in ua:
        browser = "Opera"
    elif "chrome/" in ua or "crios/" in ua:
        browser = "Chrome"
    elif "safari/" in ua:
        browser = "Safari"
    else:
        browser = "Браузер"
    if "windows" in ua:
        system = "Windows"
    elif "iphone" in ua:
        system = "iPhone"
    elif "ipad" in ua:
        system = "iPad"
    elif "android" in ua:
        system = "Android"
    elif "mac os x" in ua:
        system = "macOS"
    elif "linux" in ua:
        system = "Linux"
    else:
        system = ""
    return f"{browser} · {system}" if system else browser


def _session_location(ip: str) -> str:
    value = (ip or "").strip()
    if not value:
        return "Неизвестно"
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return value[:64]
    if address.is_private or address.is_loopback:
        return "Локальная сеть"
    return str(address)


def _session_rows(user_id: int) -> list[dict]:
    current_hash = auth.current_session_hash()
    rows = db.user_sessions(user_id)
    for row in rows:
        row["browser"] = _browser_label(str(row.get("user_agent") or ""))
        row["location"] = _session_location(str(row.get("ip") or ""))
        row["is_current"] = hmac.compare_digest(str(row.get("token_hash") or ""), current_hash)
    rows.sort(key=lambda row: not row["is_current"])
    return rows


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user = auth.current_user()
    if request.method == "POST":
        action = request.form.get("action") or "profile"
        if request.form.get("cancel_unlink") == "1":
            db.delete_telegram_unlink_code(int(user["id"]))
            flash("Отвязка Telegram отменена", "info")
            return redirect(url_for("account.profile"))
        if action == "profile":
            username = normalize_username(request.form.get("username") or "")
            email = normalize_email(request.form.get("email") or "")
            if not valid_username(username):
                flash("Логин: 3–32 символа, латиница, цифры, точка, дефис или _", "danger")
            elif not valid_email(email):
                flash("Некорректный e-mail", "danger")
            else:
                existing_username = db.get_user_by_username(username)
                existing_email = db.get_user_by_email(email)
                if existing_username and int(existing_username["id"]) != int(user["id"]):
                    flash("Этот логин уже занят", "danger")
                elif existing_email and int(existing_email["id"]) != int(user["id"]):
                    flash("Этот e-mail уже занят", "danger")
                else:
                    try:
                        db.update_user(
                            int(user["id"]),
                            name=username,
                            username=username,
                        )
                    except Exception:
                        flash("Не удалось сохранить профиль: логин или e-mail занят", "danger")
                    else:
                        current_email = normalize_email(user.get("email") or "")
                        if email == current_email:
                            flash("Профиль обновлён", "success")
                        elif not email_service.smtp_configured():
                            flash(
                                "Логин сохранён, но e-mail не изменён: отправка писем не настроена.",
                                "danger",
                            )
                        elif email_verification.send_verification(
                            int(user["id"]), email, "change"
                        ):
                            flash(
                                "На новый e-mail отправлено письмо для подтверждения. "
                                "Текущий e-mail останется активным до подтверждения.",
                                "success",
                            )
                        else:
                            flash(
                                "Логин сохранён, но письмо для подтверждения e-mail не отправлено. "
                                "Попробуйте ещё раз.",
                                "warning",
                            )
                        return redirect(url_for("account.profile"))
        elif action == "resend_email_change":
            pending = db.pending_email_change(int(user["id"]))
            if not pending:
                flash("Нет ожидающего подтверждения e-mail.", "info")
            elif not email_service.smtp_configured():
                flash("Отправка писем не настроена.", "danger")
            elif not auth.rate_limit(f"email-change-resend:{int(user['id'])}", 5, 900):
                flash("Слишком часто. Попробуйте позже.", "danger")
            elif email_verification.send_verification(
                int(user["id"]), str(pending["email"]), "change"
            ):
                flash("Письмо для подтверждения отправлено повторно.", "success")
            else:
                flash("Не удалось отправить письмо. Попробуйте позже.", "danger")
            return redirect(url_for("account.profile"))
        elif action == "cancel_email_change":
            db.delete_email_verifications(int(user["id"]), "change")
            flash("Изменение e-mail отменено.", "info")
            return redirect(url_for("account.profile"))
        elif action == "password":
            current = request.form.get("current_password") or ""
            new = request.form.get("new_password") or ""
            confirm = request.form.get("new_password2")
            if user.get("has_password", 1) and not auth.verify_password(user["password_hash"], current):
                flash("Текущий пароль неверен", "danger")
            elif confirm is not None and new != confirm:
                flash("Пароли не совпадают", "danger")
            elif auth.password_problems(new):
                for problem in auth.password_problems(new):
                    flash(problem, "danger")
            else:
                db.update_user(
                    int(user["id"]),
                    password_hash=auth.hash_password(new),
                    password_changed_at=db.utcnow(),
                    has_password=1,
                )
                db.delete_user_sessions(int(user["id"]))
                auth.login_user(db.get_user(int(user["id"])), notify=False)
                flash("Пароль изменён. Остальные сессии завершены.", "success")
                return redirect(url_for("account.profile"))
        elif action == "logout_session":
            session_id = (request.form.get("session_id") or "").strip()
            if len(session_id) != 64:
                flash("Сессия не найдена", "danger")
            elif db.delete_user_session(int(user["id"]), session_id):
                if session_id == auth.current_session_hash():
                    auth.logout_user()
                    flash("Вы вышли из аккаунта", "success")
                    return redirect(url_for("auth.login"))
                flash("Сессия завершена", "success")
            else:
                flash("Сессия не найдена", "danger")
        elif action in {"unlink_telegram", "request_unlink_telegram"}:
            if not user.get("telegram_id"):
                flash("Telegram не привязан", "info")
            elif not user.get("has_password", 1):
                flash("Сначала задайте пароль, иначе потеряете доступ к аккаунту", "danger")
            elif not auth.rate_limit(f"tg-unlink:{int(user['id'])}", 5, 600):
                flash("Слишком часто запрашиваете код. Попробуйте позже.", "danger")
            else:
                code = f"{secrets.randbelow(1000000):06d}"
                expires_at = (
                    datetime.now(timezone.utc) + timedelta(minutes=10)
                ).isoformat(timespec="seconds")
                db.set_telegram_unlink_code(
                    int(user["id"]),
                    hashlib.sha256(code.encode("utf-8")).hexdigest(),
                    expires_at,
                )
                if notifications.notify_telegram_unlink_code(user, code):
                    flash("Код подтверждения отправлен в Telegram", "success")
                else:
                    db.delete_telegram_unlink_code(int(user["id"]))
                    flash("Не удалось отправить код в Telegram", "danger")
            return redirect(url_for("account.profile"))
        elif action == "confirm_unlink_telegram":
            if not user.get("telegram_id"):
                flash("Telegram не привязан", "info")
            elif not user.get("has_password", 1):
                flash("Сначала задайте пароль, иначе потеряете доступ к аккаунту", "danger")
            else:
                record = db.get_telegram_unlink_code(int(user["id"]))
                submitted = "".join(
                    ch for ch in (request.form.get("code") or "") if ch.isdigit()
                )
                submitted_hash = hashlib.sha256(
                    submitted.encode("utf-8")
                ).hexdigest()
                try:
                    expires = datetime.fromisoformat(
                        str((record or {}).get("expires_at") or "").replace("Z", "+00:00")
                    )
                    if expires.tzinfo is None:
                        expires = expires.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    expires = datetime.min.replace(tzinfo=timezone.utc)
                attempts = int((record or {}).get("attempts") or 0)
                if not record:
                    flash("Код не найден. Запросите новый.", "danger")
                elif attempts >= 5:
                    db.delete_telegram_unlink_code(int(user["id"]))
                    flash("Слишком много попыток. Запросите новый код.", "danger")
                elif datetime.now(timezone.utc) > expires:
                    db.delete_telegram_unlink_code(int(user["id"]))
                    flash("Код истёк. Запросите новый.", "danger")
                elif not hmac.compare_digest(str(record["code_hash"]), submitted_hash):
                    db.increment_telegram_unlink_attempts(int(user["id"]))
                    flash("Неверный код подтверждения", "danger")
                else:
                    db.delete_telegram_unlink_code(int(user["id"]))
                    db.update_user(
                        int(user["id"]), telegram_id=None, telegram_username=""
                    )
                    flash("Telegram отвязан", "success")
                    return redirect(url_for("account.profile"))
            return redirect(url_for("account.profile"))
        elif action == "cancel_unlink_telegram":
            db.delete_telegram_unlink_code(int(user["id"]))
            flash("Отвязка Telegram отменена", "info")
            return redirect(url_for("account.profile"))
        elif action == "logout_all":
            db.delete_user_sessions(int(user["id"]))
            auth.login_user(db.get_user(int(user["id"])), notify=False)
            flash("Все другие сессии завершены", "success")
            return redirect(url_for("account.profile"))
        return redirect(url_for("account.profile"))
    telegram_link = None
    if not user.get("telegram_id"):
        from .auth_views import telegram_link_url
        if (
            db.get_setting("telegram_login_enabled") == "1"
            and db.get_setting("telegram_bot_username").strip()
            and db.get_setting("telegram_bot_token").strip()
        ):
            telegram_link = telegram_link_url(int(user["id"]))
    unlink_record = db.get_telegram_unlink_code(int(user["id"]))
    unlink_pending = False
    if unlink_record:
        try:
            expires = datetime.fromisoformat(
                str(unlink_record.get("expires_at") or "").replace("Z", "+00:00")
            )
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            unlink_pending = expires > datetime.now(timezone.utc)
        except (TypeError, ValueError):
            unlink_pending = False
    return render_template(
        "account/profile.html",
        user=user,
        telegram_link=telegram_link,
        telegram_unlink_pending=unlink_pending,
        pending_email_change=db.pending_email_change(int(user["id"])),
        sessions=_session_rows(int(user["id"])),
    )


# ---------------------------------------------------------------------------
# Поддержка
# ---------------------------------------------------------------------------

@bp.get("/support")
@login_required
def support():
    user = auth.current_user()
    return render_template(
        "account/support.html",
        tickets=db.user_tickets(int(user["id"])),
        active_ticket=db.active_ticket_for_user(int(user["id"])),
        user=user,
    )


@bp.post("/support/new")
@login_required
def support_new():
    user = auth.current_user()
    existing = db.active_ticket_for_user(int(user["id"]))
    if existing:
        flash("У вас уже есть активное обращение — продолжите его.", "warning")
        return redirect(url_for("account.ticket", ticket_id=existing["id"]))
    subject = (request.form.get("subject") or "").strip()
    body = (request.form.get("body") or "").strip()
    if len(subject) < 3 or len(body) < 5:
        flash("Заполните тему и описание обращения", "danger")
        return redirect(url_for("account.support"))
    ticket_id = db.create_ticket(int(user["id"]), subject, body)
    if not ticket_id:
        flash("У вас уже есть активное обращение.", "warning")
        return redirect(url_for("account.support"))
    ticket = db.get_ticket(ticket_id)
    if ticket:
        notifications.notify_support_new(ticket, body)
    flash("Обращение отправлено. Мы ответим здесь же.", "success")
    return redirect(url_for("account.ticket", ticket_id=ticket_id))


@bp.get("/support/<int:ticket_id>")
@login_required
def ticket(ticket_id: int):
    user = auth.current_user()
    ticket = db.get_ticket(ticket_id)
    if not ticket:
        abort(404)
    if int(ticket["user_id"]) != int(user["id"]) and not user.get("is_admin"):
        abort(403)
    return render_template(
        "account/ticket.html",
        ticket=ticket,
        messages=db.ticket_messages(ticket_id),
        user=user,
    )


@bp.post("/support/<int:ticket_id>/reply")
@login_required
def ticket_reply(ticket_id: int):
    user = auth.current_user()
    ticket = db.get_ticket(ticket_id)
    if not ticket or int(ticket["user_id"]) != int(user["id"]):
        abort(404)
    body = (request.form.get("body") or "").strip()
    if len(body) < 2:
        flash("Введите сообщение", "danger")
    else:
        db.add_ticket_message(ticket_id, int(user["id"]), body, is_admin=False)
        notifications.notify_support_user_reply(ticket, body)
        flash("Сообщение отправлено", "success")
    return redirect(url_for("account.ticket", ticket_id=ticket_id))


@bp.post("/support/<int:ticket_id>/close")
@login_required
def ticket_close(ticket_id: int):
    user = auth.current_user()
    ticket = db.get_ticket(ticket_id)
    if not ticket or int(ticket["user_id"]) != int(user["id"]):
        abort(404)
    db.set_ticket_status(ticket_id, "closed")
    flash("Обращение закрыто", "success")
    return redirect(url_for("account.ticket", ticket_id=ticket_id))
