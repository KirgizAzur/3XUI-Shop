"""Сборка Flask-приложения."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, g, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from . import __version__ as APP_VERSION
from . import alerts_worker, auth, backup_worker, config, db, provisioning, telegram_app, telegram_bot, updater
from .durations import duration_label, duration_short
from .utils import (
    fmt_date,
    fmt_dt,
    fmt_money,
    parse_features,
    relative_time,
    status_badge,
    status_label,
    subscription_code,
)

csrf = CSRFProtect()
logger = logging.getLogger(__name__)


def _asset_version() -> str:
    static = Path(__file__).resolve().parent / "static"
    try:
        stamp = max(
            (static / "css" / "app.css").stat().st_mtime,
            (static / "js" / "app.js").stat().st_mtime,
        )
        return str(int(stamp))
    except OSError:
        return "1"


def create_app() -> Flask:
    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
        static_url_path="/static",
    )
    app.config.update(
        SECRET_KEY=config.SECRET_KEY,
        SESSION_COOKIE_NAME="xshop_state",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.SESSION_COOKIE_SECURE,
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        MAX_CONTENT_LENGTH=config.MAX_CONTENT_LENGTH,
        WTF_CSRF_TIME_LIMIT=None,
        TEMPLATES_AUTO_RELOAD=bool(__debug__),
        SEND_FILE_MAX_AGE_DEFAULT=0,
        ASSET_VERSION=_asset_version(),
    )
    if config.BEHIND_PROXY:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=1,
            x_proto=1,
            x_host=1,
            x_prefix=1,
        )
    if config.BASE_PATH:
        app.config["APPLICATION_ROOT"] = config.BASE_PATH
        app.config["SESSION_COOKIE_PATH"] = config.BASE_PATH
        app.config["WTF_CSRF_COOKIE_PATH"] = config.BASE_PATH

    db.init_db()
    db.cleanup_sessions()
    csrf.init_app(app)

    from .views import account, admin, auth_views, public, webhooks

    app.register_blueprint(public.bp)
    app.register_blueprint(auth_views.bp)
    app.register_blueprint(account.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(webhooks.bp)
    app.register_blueprint(telegram_bot.bp)
    app.register_blueprint(telegram_app.bp)
    csrf.exempt(webhooks.bp)
    csrf.exempt(telegram_bot.bp)
    csrf.exempt(telegram_app.bp)

    @app.before_request
    def load_context():
        g.current_user = auth.load_user()
        g.settings = db.get_settings()
        g.started_at = datetime.now(timezone.utc)
        if request.endpoint in {"static", None}:
            return None
        if not request.path.startswith("/static"):
            maintenance = g.settings.get("maintenance_mode") == "1"
            user = g.current_user
            allowed = (
                request.endpoint in {
                    "auth.login", "auth.register", "public.health",
                    "public.terms", "public.privacy",
                }
                or request.path.startswith("/static")
                or (user and user.get("is_admin"))
            )
            if maintenance and not allowed:
                return render_template("maintenance.html"), 503
        return None

    @app.after_request
    def finalize(response):
        if g.get("clear_session"):
            auth.clear_session_cookie(response)
        else:
            auth.set_session_cookie(response)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if request.is_secure or config.PUBLIC_URL.startswith("https://"):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: https://t.me https://yookassa.ru https://static.yoomoney.ru; "
            "style-src 'self' 'unsafe-inline' https://yookassa.ru https://static.yoomoney.ru; "
            "script-src 'self' https://telegram.org https://yookassa.ru https://static.yoomoney.ru; "
            "font-src 'self' data: https://yookassa.ru https://static.yoomoney.ru; "
            "connect-src 'self' https://yookassa.ru https://yoomoney.ru https://static.yoomoney.ru; "
            "frame-src https://oauth.telegram.org https://yookassa.ru https://yoomoney.ru https://static.yoomoney.ru; "
            "frame-ancestors 'self'; base-uri 'self'; form-action 'self' https:",
        )
        if request.path.startswith(("/account", "/admin")):
            response.headers.setdefault("Cache-Control", "no-store")
        if response.mimetype == "text/html":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.context_processor
    def inject_globals():
        settings = g.get("settings") or db.get_settings()
        brand = settings.get("brand_name") or ""
        configured_domain = (settings.get("brand_domain") or "").strip().rstrip("/")
        if configured_domain and not configured_domain.startswith(("http://", "https://")):
            configured_domain = "https://" + configured_domain
        if configured_domain:
            configured_domain += request.script_root.rstrip("/")
        telegram_bot_username = (settings.get("telegram_bot_username") or "").strip().lstrip("@")
        theme = (settings.get("theme") or "dark").strip()
        if theme not in {"dark", "light"}:
            theme = "dark"
        theme_color = (settings.get("theme_color") or "blue").strip()
        if theme_color not in {"blue", "pink", "green", "orange", "red", "purple"}:
            theme_color = "blue"
        telegram_ready = (
            settings.get("telegram_login_enabled") == "1"
            and bool(telegram_bot_username)
            and bool((settings.get("telegram_bot_token") or "").strip())
        )
        is_admin_user = bool(g.get("current_user") and g.get("current_user", {}).get("is_admin"))
        admin_nav_stats = None
        update_state = None
        if is_admin_user and request.path.startswith("/admin"):
            try:
                admin_nav_stats = db.admin_stats()
            except Exception:
                logger.exception("Не удалось посчитать admin nav stats")
            try:
                # В production проверяем обновления при заходе в админку (кэш 2 мин),
                # чтобы кнопка «Обновить» появлялась сама, когда вышла новая версия.
                if not app.config.get("TESTING"):
                    updater.check_for_update()
                update_state = updater.quick_state()
            except Exception:
                logger.exception("Не удалось получить состояние обновлений")
        return {
            "settings": settings,
            "brand_name": brand,
            "current_user": g.get("current_user"),
            "is_admin": is_admin_user,
            "admin_nav_stats": admin_nav_stats,
            "app_version": APP_VERSION,
            "update_state": update_state,
            "current_year": datetime.now().year,
            "asset_version": app.config.get("ASSET_VERSION", "1"),
            "theme": theme,
            "theme_color": theme_color,
            "site_url": config.PUBLIC_URL or configured_domain or request.url_root.rstrip("/"),
            "telegram_ready": telegram_ready,
            "telegram_bot_username": telegram_bot_username,
        }

    @app.template_filter("money")
    def _money(value, currency="RUB"):
        return fmt_money(value, currency)

    @app.template_filter("dt")
    def _dt(value, with_time=True):
        return fmt_dt(value, (g.get("settings") or {}).get("timezone", "Europe/Moscow"), with_time)

    @app.template_filter("date")
    def _date(value):
        return fmt_date(value, (g.get("settings") or {}).get("timezone", "Europe/Moscow"))

    @app.template_filter("expiry")
    def _expiry(value):
        if db.is_unlimited_expiry(value):
            return "Бессрочно"
        return fmt_dt(value, (g.get("settings") or {}).get("timezone", "Europe/Moscow"))

    @app.template_filter("relative")
    def _relative(value):
        return relative_time(value, (g.get("settings") or {}).get("timezone", "Europe/Moscow"))

    @app.template_filter("status")
    def _status(value):
        return status_label(value)

    @app.template_filter("status_badge")
    def _status_badge(value):
        return status_badge(value)

    @app.template_filter("features")
    def _features(value):
        return parse_features(value)

    @app.template_filter("key_code")
    def _key_code(key):
        return subscription_code((key or {}).get("sub_token"), (key or {}).get("id"))

    @app.template_filter("duration")
    def _duration(value, unit="month"):
        return duration_label(value, unit)

    @app.template_filter("duration_short")
    def _duration_short(value, unit="month"):
        return duration_short(value, unit)

    @app.template_filter("method")
    def _method(value):
        return {
            "balance": "Баланс",
            "yookassa": "ЮKassa",
            "yookassa_embedded": "Карта / СБП на сайте",
            "yookassa_sbp": "СБП по QR-коду",
            "cryptobot": "CryptoBot",
            "heleket": "Heleket",
            "platega": "Platega",
            "manual": "Ручной перевод",
        }.get(value, value or "—")

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("error.html", code=403, title="Доступ запрещён",
                               message="У вас нет прав для просмотра этой страницы."), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template("error.html", code=404, title="Страница не найдена",
                               message="Возможно, ссылка устарела или страница была удалена."), 404

    @app.errorhandler(500)
    def server_error(error):
        logging.getLogger(__name__).exception("Внутренняя ошибка")
        return render_template("error.html", code=500, title="Что-то пошло не так",
                               message="Мы уже разбираемся. Попробуйте обновить страницу чуть позже."), 500

    @app.errorhandler(413)
    def too_large(error):
        return render_template("error.html", code=413, title="Слишком большой запрос",
                               message="Размер данных превышает допустимый."), 413

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        return render_template(
            "error.html", code=400, title="Форма устарела",
            message="Обновите страницу и попробуйте ещё раз. Если вы вошли в другом окне, войдите заново.",
        ), 400

    @app.route("/favicon.ico")
    def favicon():
        return redirect(url_for("static", filename="img/favicon.svg"))

    telegram_bot.ensure_webhook_async()
    provisioning.start_expired_keys_cleanup()
    if config.CLEANUP_ENABLED:
        backup_worker.start()
        alerts_worker.start()
    return app
