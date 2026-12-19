"""Публичные страницы: лендинг, тарифы, правовые документы."""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, request, send_from_directory, url_for

from .. import __version__, config, connect_guide, db
from ..auth import current_user
from ..durations import duration_to_months
from ..utils import plan_discount_percent

bp = Blueprint("public", __name__)


@bp.get("/media/<path:filename>")
def media(filename: str):
    """Публичные изображения оформления, загруженные из админки."""
    return send_from_directory(config.UPLOAD_DIR, filename, max_age=3600)


def _landing_data() -> dict:
    groups = db.plans_by_host(active_only=True)
    plans = [plan for group in groups for plan in group["plans"]]
    hosts = db.list_hosts(active_only=True)
    cheapest = min(
        (
            float(option["price"])
            for plan in plans
            for option in (plan.get("price_options") or [{"price": plan["price"]}])
        ),
        default=0,
    )
    stats = db.admin_stats()
    for group in groups:
        for plan in group["plans"]:
            plan["per_month"] = round(
                float(plan["price"]) / max(0.01, duration_to_months(
                    plan.get("duration_value") or plan["months"],
                    plan.get("duration_unit") or "month",
                )), 0,
            )
            plan["discount_percent"] = plan_discount_percent(plan["price"], plan.get("old_price"))
    return {
        "groups": groups,
        "hosts": hosts,
        "host_count": len(hosts),
        "plan_count": len(plans),
        "cheapest": cheapest,
        "key_count": stats["keys"],
        "user_count": stats["users"],
    }


@bp.get("/")
def index():
    data = _landing_data()
    user = current_user()
    return render_template("landing.html", user=user, **data)


@bp.get("/tariffs")
def tariffs():
    data = _landing_data()
    selected_host = request.args.get("host", type=int)
    return render_template(
        "tariffs.html",
        selected_host=selected_host,
        **data,
    )


@bp.get("/connect")
def connect():
    settings = db.get_settings()
    return render_template(
        "connect.html",
        intro=(settings.get("connect_intro") or "").strip(),
        devices=connect_guide.public_devices(
            settings.get("connect_devices") or "",
            settings.get("connect_apps") or "",
        ),
    )


@bp.get("/legal/terms")
def terms():
    return render_template("legal.html", title="Условия использования",
                           text=(db.get_setting("terms_text") or "").strip())


@bp.get("/legal/privacy")
def privacy():
    return render_template("legal.html", title="Политика конфиденциальности",
                           text=(db.get_setting("privacy_text") or "").strip())


@bp.get("/healthz")
def health():
    try:
        db.get_settings()
        return jsonify({"ok": True, "version": __version__})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(exc)}), 500


@bp.get("/robots.txt")
def robots():
    prefix = request.script_root.rstrip("/")
    body = (
        "User-agent: *\n"
        f"Disallow: {prefix}/admin/\n"
        f"Disallow: {prefix}/account/\n"
        f"Disallow: {prefix}/order/\n"
        "Allow: /\n"
    )
    return body, 200, {"Content-Type": "text/plain; charset=utf-8"}


@bp.get("/go/account")
def go_account():
    if current_user():
        return redirect(url_for("account.dashboard"))
    return redirect(url_for("auth.login"))
