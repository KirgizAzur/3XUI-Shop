"""Регистрация, вход и выход (логин/пароль и Telegram)."""

from __future__ import annotations

import hashlib
import secrets

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .. import auth, config, db, email_service, notifications
from ..auth import rate_limit
from ..telegram_auth import TelegramAuthError, verify_telegram_login
from ..utils import (
    normalize_email,
    normalize_username,
    safe_next,
    valid_email,
    valid_username,
)

bp = Blueprint("auth", __name__)

TELEGRAM_LINK_SALT = "shopweb-telegram-link"


def _telegram_link_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.secret_key, salt=TELEGRAM_LINK_SALT)


def telegram_link_url(user_id: int) -> str:
    token = _telegram_link_serializer().dumps(int(user_id))
    return url_for("auth.telegram_link", token=token, _external=True)


def _first_user_hint() -> bool:
    return db.count_users() == 0


def _telegram_configured() -> bool:
    return (
        db.get_setting("telegram_login_enabled") == "1"
        and bool(db.get_setting("telegram_bot_username").strip())
        and bool(db.get_setting("telegram_bot_token").strip())
    )


@bp.route("/register", methods=["GET", "POST"])
def register():
    if auth.current_user():
        return redirect(url_for("account.dashboard"))
    if db.get_setting("registration_enabled", "1") != "1":
        return render_template("auth/register_closed.html"), 403

    next_url = safe_next(
        request.values.get("next"),
        url_for("account.dashboard", welcome=1),
    )
    ref_code = (request.values.get("ref") or "").strip()

    if request.method == "POST":
        if not rate_limit(f"register:{auth.client_ip()}", 8, 3600):
            flash("Слишком много попыток регистрации. Попробуйте через час.", "danger")
            return render_template(
                "auth/register.html", next_url=next_url, ref_code=ref_code,
                telegram_ready=_telegram_configured(),
            ), 429

        username = normalize_username(request.form.get("username") or "")
        email = normalize_email(request.form.get("email") or "")
        password = request.form.get("password") or ""
        password2 = request.form.get("password2") or ""
        terms = request.form.get("terms") == "on"
        website = (request.form.get("website") or "").strip()

        errors: list[str] = []
        if website:
            errors.append("Не удалось создать аккаунт")
        if not valid_username(username):
            errors.append("Логин: 3–32 символа, латиница, цифры, точка, дефис или _")
        if not valid_email(email):
            errors.append("Укажите корректный e-mail для восстановления пароля")
        if password != password2:
            errors.append("Пароли не совпадают")
        errors.extend(auth.password_problems(password))
        if not terms:
            errors.append("Подтвердите согласие с условиями")
        if not errors:
            if db.get_user_by_username(username):
                flash("Этот логин уже занят", "danger")
                return render_template(
                    "auth/register.html", next_url=next_url, ref_code=ref_code,
                    form={"username": username, "email": email},
                    telegram_ready=_telegram_configured(),
                ), 409
            if db.get_user_by_email(email):
                flash("Этот e-mail уже зарегистрирован", "danger")
                return render_template(
                    "auth/register.html", next_url=next_url, ref_code=ref_code,
                    form={"username": username, "email": email},
                    telegram_ready=_telegram_configured(),
                ), 409
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "auth/register.html", next_url=next_url, ref_code=ref_code,
                form={"username": username, "email": email},
                telegram_ready=_telegram_configured(),
            ), 400

        user, first_admin = db.create_user(
            email=email,
            password_hash=auth.hash_password(password),
            name=username,
            referred_by_code=ref_code,
            username=username,
            allow_username_suffix=False,
        )
        if not user:
            flash("Такой логин или e-mail уже занят", "danger")
            return render_template(
                "auth/register.html", next_url=next_url, ref_code=ref_code,
                form={"username": username, "email": email},
                telegram_ready=_telegram_configured(),
            ), 409

        auth.login_user(user)
        notifications.notify_new_user(user, first_admin=first_admin)
        if first_admin:
            flash("Вы зарегистрированы первым — вам выдан доступ администратора.", "success")
            return redirect(url_for("admin.dashboard"))
        flash("Аккаунт создан. Добро пожаловать!", "success")
        return redirect(safe_next(request.form.get("next"), url_for("account.dashboard", welcome=1)))

    return render_template(
        "auth/register.html",
        next_url=next_url,
        ref_code=ref_code,
        first_user=_first_user_hint(),
        telegram_ready=_telegram_configured(),
    )


@bp.route("/login", methods=["GET", "POST"])
def login():
    if auth.current_user():
        return redirect(url_for("account.dashboard"))
    next_url = safe_next(request.values.get("next"), url_for("account.dashboard"))
    if request.args.get("banned"):
        flash("Аккаунт заблокирован. Обратитесь в поддержку.", "danger")

    if request.method == "POST":
        login_value = normalize_username(request.form.get("login") or "")
        password = request.form.get("password") or ""
        remember = request.form.get("remember") == "on"

        if not rate_limit(f"login:{auth.client_ip()}", 12, 900) or not rate_limit(
            f"login-name:{login_value.lower()}", 6, 900
        ):
            flash("Слишком много попыток входа. Подождите 15 минут.", "danger")
            return render_template(
                "auth/login.html", next_url=next_url, login=login_value,
                telegram_ready=_telegram_configured(),
            ), 429

        user = db.get_user_by_username(login_value)
        if not user and valid_email(login_value):
            user = db.get_user_by_email(login_value)
        if not user:
            flash("Неверный логин или пароль", "danger")
            return render_template(
                "auth/login.html", next_url=next_url, login=login_value,
                telegram_ready=_telegram_configured(),
            ), 401
        if not user.get("has_password", 1):
            flash("Этот аккаунт создан через Telegram. Войдите через Telegram.", "danger")
            return render_template(
                "auth/login.html", next_url=next_url, login=login_value,
                telegram_ready=_telegram_configured(),
            ), 401
        if not auth.verify_password(user["password_hash"], password):
            flash("Неверный логин или пароль", "danger")
            return render_template(
                "auth/login.html", next_url=next_url, login=login_value,
                telegram_ready=_telegram_configured(),
            ), 401
        if user.get("is_banned"):
            flash("Аккаунт заблокирован. Обратитесь в поддержку.", "danger")
            return render_template(
                "auth/login.html", next_url=next_url, login=login_value,
                telegram_ready=_telegram_configured(),
            ), 403

        auth.login_user(user, remember=remember)
        db.touch_login(int(user["id"]))
        flash("С возвращением!", "success")
        return redirect(safe_next(request.form.get("next"), url_for("account.dashboard")))

    return render_template(
        "auth/login.html", next_url=next_url, login="",
        telegram_ready=_telegram_configured(),
    )


@bp.get("/auth/telegram")
def telegram_callback():
    if not _telegram_configured():
        flash("Вход через Telegram не настроен", "danger")
        return redirect(url_for("auth.login"))
    if not rate_limit(f"tg-login:{auth.client_ip()}", 20, 300):
        flash("Слишком много попыток входа. Попробуйте позже.", "danger")
        return redirect(url_for("auth.login"))

    data = request.args.to_dict()
    try:
        tg = verify_telegram_login(data, db.get_setting("telegram_bot_token"))
    except TelegramAuthError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("auth.login"))

    user = db.get_user_by_telegram_id(tg["id"])
    first_admin = False
    created = False
    if user:
        if user.get("is_banned"):
            flash("Аккаунт заблокирован. Обратитесь в поддержку.", "danger")
            return redirect(url_for("auth.login"))
        db.update_user(
            int(user["id"]),
            telegram_username=tg["username"],
            avatar_url=tg["photo_url"] or user.get("avatar_url") or "",
        )
    else:
        if db.get_setting("registration_enabled", "1") != "1":
            flash("Регистрация закрыта. Вход через Telegram для новых аккаунтов недоступен.", "danger")
            return redirect(url_for("auth.login"))
        desired = tg["username"] or f"tg{tg['id']}"
        if not valid_username(desired):
            desired = f"tg{tg['id']}"
        display_name = " ".join(
            part for part in (tg["first_name"], tg["last_name"]) if part
        ).strip() or desired
        user, first_admin = db.create_user(
            email=f"tg{tg['id']}@telegram.local",
            password_hash=auth.hash_password(secrets.token_urlsafe(32)),
            name=display_name,
            username=desired[:32],
            telegram_id=tg["id"],
            telegram_username=tg["username"],
            avatar_url=tg["photo_url"],
            has_password=0,
        )
        if not user:
            # Аккаунт мог быть создан параллельно этим же Telegram ID.
            user = db.get_user_by_telegram_id(tg["id"])
            if not user:
                flash("Не удалось создать аккаунт через Telegram", "danger")
                return redirect(url_for("auth.login"))
        else:
            created = True

    auth.login_user(user, remember=True)
    db.touch_login(int(user["id"]))
    if created:
        notifications.notify_new_user(user, first_admin=first_admin)
    if first_admin:
        flash("Аккаунт создан через Telegram — вы первый пользователь и администратор.", "success")
        return redirect(url_for("admin.dashboard"))
    flash("Вход через Telegram выполнен.", "success")
    return redirect(url_for("account.dashboard"))


@bp.get("/auth/telegram/link/<token>")
@auth.login_required
def telegram_link(token: str):
    current = auth.current_user()
    if not _telegram_configured():
        flash("Вход через Telegram не настроен", "danger")
        return redirect(url_for("account.profile"))
    try:
        linked_user_id = int(_telegram_link_serializer().loads(token, max_age=900))
    except (BadSignature, SignatureExpired, ValueError):
        flash("Ссылка для привязки Telegram истекла. Обновите страницу.", "danger")
        return redirect(url_for("account.profile"))
    if linked_user_id != int(current["id"]):
        flash("Эта ссылка привязки относится к другому аккаунту", "danger")
        return redirect(url_for("account.profile"))
    if not rate_limit(f"tg-link:{auth.client_ip()}", 20, 300):
        flash("Слишком много попыток. Попробуйте позже.", "danger")
        return redirect(url_for("account.profile"))

    try:
        tg = verify_telegram_login(
            request.args.to_dict(), db.get_setting("telegram_bot_token")
        )
    except TelegramAuthError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("account.profile"))

    other = db.get_user_by_telegram_id(tg["id"])
    if other and int(other["id"]) != int(current["id"]):
        flash("Этот Telegram уже привязан к другому аккаунту", "danger")
        return redirect(url_for("account.profile"))
    if current.get("telegram_id") and int(current["telegram_id"]) != int(tg["id"]):
        flash("К аккаунту уже привязан другой Telegram", "danger")
        return redirect(url_for("account.profile"))

    db.update_user(
        int(current["id"]),
        telegram_id=tg["id"],
        telegram_username=tg["username"],
        avatar_url=tg["photo_url"] or current.get("avatar_url") or "",
    )
    flash("Telegram привязан. Теперь можно входить через Telegram.", "success")
    return redirect(url_for("account.profile"))


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    smtp_ready = email_service.smtp_configured()
    if request.method == "POST":
        email = normalize_email(request.form.get("email") or "")
        if not valid_email(email):
            flash("Укажите корректный e-mail", "danger")
        elif not rate_limit(f"forgot:{auth.client_ip()}", 6, 3600) or not rate_limit(
            f"forgot-email:{email}", 3, 3600
        ):
            flash("Слишком много запросов. Попробуйте позже.", "danger")
        elif not smtp_ready:
            flash(
                "Автоматическая отправка писем пока не настроена. Напишите в поддержку.",
                "danger",
            )
        else:
            user = db.get_user_by_email(email)
            if user and not user.get("is_banned"):
                token = secrets.token_urlsafe(32)
                ttl = int(db.get_setting("reset_link_ttl_minutes", "60") or 60)
                db.create_password_reset(
                    int(user["id"]),
                    hashlib.sha256(token.encode()).hexdigest(),
                    ttl,
                )
                reset_path = url_for("auth.reset_password", token=token)
                public = (config.PUBLIC_URL or "").rstrip("/")
                reset_url = f"{public}{reset_path}" if public else url_for(
                    "auth.reset_password", token=token, _external=True
                )
                email_service.send_password_reset(email, reset_url)
            flash(
                "Если такой e-mail зарегистрирован, мы отправили ссылку для восстановления.",
                "success",
            )
            return redirect(url_for("auth.login"))
        return render_template(
            "auth/forgot.html",
            support_email=db.get_setting("support_email", ""),
            support_telegram=db.get_setting("support_telegram", ""),
            smtp_ready=smtp_ready,
        )
    return render_template(
        "auth/forgot.html",
        support_email=db.get_setting("support_email", ""),
        support_telegram=db.get_setting("support_telegram", ""),
        smtp_ready=smtp_ready,
    )


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset_password(token: str):
    token_hash = hashlib.sha256((token or "").encode()).hexdigest()
    reset = db.get_password_reset(token_hash)
    if not reset:
        flash("Ссылка для восстановления недействительна или истекла.", "danger")
        return redirect(url_for("auth.forgot"))
    if request.method == "POST":
        if not rate_limit(f"reset:{auth.client_ip()}", 10, 900):
            flash("Слишком много попыток. Попробуйте позже.", "danger")
            return render_template("auth/reset.html", token=token), 429
        password = request.form.get("password") or ""
        password2 = request.form.get("password2") or ""
        if password != password2:
            flash("Пароли не совпадают", "danger")
        elif auth.password_problems(password):
            for problem in auth.password_problems(password):
                flash(problem, "danger")
        else:
            db.update_user(
                int(reset["user_id"]),
                password_hash=auth.hash_password(password),
                password_changed_at=db.utcnow(),
                has_password=1,
            )
            db.delete_user_sessions(int(reset["user_id"]))
            db.consume_password_reset(int(reset["id"]))
            flash("Пароль изменён. Войдите с новым паролем.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset.html", token=token)


@bp.post("/logout")
@auth.login_required
def logout():
    auth.logout_user()
    flash("Вы вышли из аккаунта.", "success")
    return redirect(url_for("public.index"))

