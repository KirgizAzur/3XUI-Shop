"""Публичные страницы: лендинг, тарифы, правовые документы."""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

from .. import db
from ..auth import current_user
from ..durations import duration_to_months
from ..utils import plan_discount_percent

bp = Blueprint("public", __name__)


def _landing_data() -> dict:
    plan_groups = db.plans_by_host(active_only=True)
    hosts = db.list_hosts(active_only=True)
    by_host = {int(group["host_id"]): group for group in plan_groups}
    groups = []
    for host in hosts:
        groups.append(
            by_host.get(
                int(host["id"]),
                {
                    "host_id": int(host["id"]),
                    "host_name": host["name"],
                    "server_label": host.get("server_label") or "",
                    "flag": host.get("flag") or "🌍",
                    "plans": [],
                },
            )
        )
    plans = [plan for group in groups for plan in group["plans"]]
    cheapest = min((float(p["price"]) for p in plans), default=0)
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
        return jsonify({"ok": True, "version": "1.0.0"})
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
