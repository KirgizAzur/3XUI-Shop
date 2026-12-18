"""Регистрация, вход и выход (логин/пароль и Telegram)."""

from __future__ import annotations

import hashlib
import secrets

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .. import auth, config, db, email_service, email_verification, notifications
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

        is_first_user = db.count_users() == 0
        verify_required = not is_first_user and email_service.smtp_configured()
        password_hash = auth.hash_password(password)

        if verify_required:
            pending_username = db.get_pending_registration_by_username(username)
            if pending_username and (
                (pending_username.get("email") or "").lower() != email.lower()
            ):
                flash("Этот логин уже занят", "danger")
                return render_template(
                    "auth/register.html", next_url=next_url, ref_code=ref_code,
                    form={"username": username, "email": email},
                    telegram_ready=_telegram_configured(),
                ), 409
            token, token_hash = email_verification.new_token()
            pending = db.create_pending_registration(
                email=email,
                username=username,
                name=username,
                password_hash=password_hash,
                ref_code=ref_code,
                token_hash=token_hash,
            )
            if not pending:
                flash("Такой логин или e-mail уже занят", "danger")
                return render_template(
                    "auth/register.html", next_url=next_url, ref_code=ref_code,
                    form={"username": username, "email": email},
                    telegram_ready=_telegram_configured(),
                ), 409
            sent = email_verification.send_pending_registration(email, token)
            session["verify_email"] = email
            if sent:
                flash(
                    "Мы отправили письмо для подтверждения e-mail. "
                    "Аккаунт будет создан после перехода по ссылке.",
                    "success",
                )
            else:
                flash(
                    "Не удалось отправить письмо. Аккаунт пока не создан — "
                    "запросите письмо повторно или попробуйте позже.",
                    "warning",
                )
            return redirect(url_for("auth.verify_email"))

        user, first_admin = db.create_user(
            email=email,
            password_hash=password_hash,
            name=username,
            referred_by_code=ref_code,
            username=username,
            allow_username_suffix=False,
            email_verified=1,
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
            pending = db.get_pending_registration_by_login(login_value)
            if pending and auth.verify_password(pending["password_hash"], password):
                session["verify_email"] = pending["email"]
                flash(
                    "Подтвердите e-mail. Аккаунт ещё не создан — перейдите по ссылке "
                    "из письма или запросите письмо повторно.",
                    "warning",
                )
                return redirect(url_for("auth.verify_email"))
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
        if not user.get("email_verified", 1):
            session["verify_email"] = user["email"]
            flash(
                "Подтвердите e-mail. Мы отправили ссылку на вашу почту — "
                "проверьте письмо или запросите его повторно.",
                "warning",
            )
            return redirect(url_for("auth.verify_email"))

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
        if not user.get("email_verified", 1):
            session["verify_email"] = user["email"]
            flash(
                "Подтвердите e-mail, чтобы войти в аккаунт.", "warning"
            )
            return redirect(url_for("auth.verify_email"))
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
                email_verified=1,
            )
            db.delete_user_sessions(int(reset["user_id"]))
            db.delete_email_verifications(int(reset["user_id"]))
            db.consume_password_reset(int(reset["id"]))
            flash("Пароль изменён. Войдите с новым паролем.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset.html", token=token)


@bp.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    """Страница ожидания подтверждения e-mail и повторной отправки письма."""
    smtp_ready = email_service.smtp_configured()
    pending = normalize_email(session.get("verify_email") or "")
    if request.method == "POST":
        email = normalize_email(request.form.get("email") or pending)
        if not valid_email(email):
            flash("Укажите корректный e-mail", "danger")
        elif not smtp_ready:
            flash(
                "Отправка писем пока не настроена. Обратитесь к администратору.",
                "danger",
            )
        elif not rate_limit(f"verify-resend:{auth.client_ip()}", 8, 900) or not rate_limit(
            f"verify-resend-email:{email}", 5, 900
        ):
            flash("Слишком много запросов. Попробуйте позже.", "danger")
        else:
            user = db.get_user_by_email(email)
            pending_reg = None
            sent = False
            if user:
                if not user.get("is_banned") and not user.get("email_verified", 1):
                    sent = email_verification.send_verification(
                        int(user["id"]), email, "register"
                    )
            else:
                pending_reg = db.get_pending_registration_by_email(email)
                if pending_reg:
                    token, token_hash = email_verification.new_token()
                    if db.update_pending_registration_token(
                        int(pending_reg["id"]), token_hash
                    ):
                        sent = email_verification.send_pending_registration(
                            email, token
                        )
                    else:
                        pending_reg = None
            needs_verification = bool(
                (user and not user.get("is_banned") and not user.get("email_verified", 1))
                or pending_reg
            )
            if needs_verification:
                session["verify_email"] = email
            else:
                session.pop("verify_email", None)
            if needs_verification and not sent:
                flash(
                    "Не удалось отправить письмо. Попробуйте ещё раз позже.",
                    "danger",
                )
            else:
                flash(
                    "Если аккаунт с таким e-mail существует и ещё не подтверждён, "
                    "мы отправили письмо со ссылкой.",
                    "success",
                )
            return redirect(url_for("auth.verify_email"))
        return render_template(
            "auth/verify_email.html",
            email=email,
            smtp_ready=smtp_ready,
        )
    return render_template(
        "auth/verify_email.html",
        email=pending,
        smtp_ready=smtp_ready,
    )


def _verify_done_page(next_url: str):
    """Промежуточная страница после входа по ссылке из письма.

    Она сообщает открытой вкладке регистрации, что почта подтверждена, и
    пытается закрыть вкладку, открытую из письма. Если рядом нет вкладки
    регистрации (письмо открыли на другом устройстве), просто ведёт в аккаунт.
    """
    return render_template(
        "auth/verify_done.html",
        next_url=next_url,
        signal=secrets.token_hex(12),
    )


def _complete_pending_registration(pending: dict):
    """Создаёт аккаунт только после перехода по ссылке из письма."""
    pending_id = int(pending["id"])
    email = normalize_email(pending.get("email") or "")
    username = (pending.get("username") or "").strip().lstrip("@")
    if not valid_email(email) or not valid_username(username):
        db.delete_pending_registration(pending_id)
        flash("Данные регистрации повреждены. Зарегистрируйтесь заново.", "danger")
        return redirect(url_for("auth.register"))
    if db.get_user_by_email(email) or db.get_user_by_username(username):
        db.delete_pending_registration(pending_id)
        flash(
            "Этот e-mail или логин уже занят. Войдите или зарегистрируйтесь заново.",
            "danger",
        )
        return redirect(url_for("auth.register"))
    user, first_admin = db.create_user(
        email=email,
        password_hash=str(pending.get("password_hash") or ""),
        name=str(pending.get("name") or username),
        referred_by_code=str(pending.get("ref_code") or ""),
        username=username,
        allow_username_suffix=False,
        email_verified=1,
    )
    if not user:
        db.delete_pending_registration(pending_id)
        flash(
            "Не удалось создать аккаунт: логин или e-mail уже занят. "
            "Зарегистрируйтесь заново.",
            "danger",
        )
        return redirect(url_for("auth.register"))
    db.delete_pending_registration(pending_id)
    db.cleanup_pending_registrations()
    notifications.notify_new_user(user, first_admin=first_admin)
    session.pop("verify_email", None)
    current = auth.current_user()
    if current and int(current["id"]) != int(user["id"]):
        flash(
            "E-mail подтверждён, аккаунт создан. Войдите в новый аккаунт.",
            "success",
        )
        return redirect(url_for("auth.login"))
    auth.login_user(user)
    flash("E-mail подтверждён. Аккаунт создан, вы вошли.", "success")
    if first_admin:
        return _verify_done_page(url_for("admin.dashboard"))
    return _verify_done_page(url_for("account.dashboard"))


@bp.get("/verify-email/<token>")
def verify_email_token(token: str):
    token_hash = hashlib.sha256((token or "").encode("utf-8")).hexdigest()
    pending = db.claim_pending_registration(token_hash)
    if pending:
        return _complete_pending_registration(pending)
    record = db.get_email_verification(token_hash)
    if not record:
        flash(
            "Ссылка подтверждения недействительна или истекла. "
            "Запросите письмо повторно.",
            "danger",
        )
        return redirect(url_for("auth.verify_email"))

    user = db.get_user(int(record["user_id"]))
    if not user:
        flash("Аккаунт не найден.", "danger")
        return redirect(url_for("auth.login"))
    if user.get("is_banned"):
        flash("Аккаунт заблокирован. Обратитесь в поддержку.", "danger")
        return redirect(url_for("auth.login"))

    purpose = str(record.get("purpose") or "register")
    target = normalize_email(record.get("email") or "")
    user_id = int(user["id"])
    if purpose == "change":
        if not valid_email(target):
            flash("Некорректный e-mail в ссылке подтверждения.", "danger")
            return redirect(url_for("auth.login"))
        existing = db.get_user_by_email(target)
        if existing and int(existing["id"]) != user_id:
            db.delete_email_verifications(user_id, "change")
            flash(
                "Этот e-mail уже занят другим аккаунтом. Изменение отменено.",
                "danger",
            )
            return redirect(url_for("auth.login"))
        db.update_user(user_id, email=target, email_verified=1)
        db.delete_email_verifications(user_id)
        session.pop("verify_email", None)
        current = auth.current_user()
        if current and int(current["id"]) == user_id:
            flash("E-mail изменён и подтверждён.", "success")
            return redirect(url_for("account.profile"))
        flash("E-mail изменён и подтверждён. Войдите с новым адресом.", "success")
        return redirect(url_for("auth.login"))

    current_email = normalize_email(user.get("email") or "")
    if target and target != current_email:
        db.delete_email_verifications(user_id, "register")
        flash(
            "E-mail аккаунта уже изменился. Запросите новое письмо подтверждения.",
            "warning",
        )
        session["verify_email"] = current_email
        return redirect(url_for("auth.verify_email"))
    db.update_user(user_id, email_verified=1)
    db.delete_email_verifications(user_id)
    session.pop("verify_email", None)
    current = auth.current_user()
    if current and int(current["id"]) == user_id:
        flash("E-mail подтверждён.", "success")
        return redirect(url_for("account.dashboard"))
    if current:
        flash("E-mail подтверждён. Войдите в нужный аккаунт.", "success")
        return redirect(url_for("auth.login"))
    auth.login_user(user)
    flash("E-mail подтверждён. Вы вошли в аккаунт.", "success")
    return _verify_done_page(url_for("account.dashboard"))


@bp.get("/verify-email/status")
def verify_email_status():
    """Статус подтверждения для страницы ожидания: позволяет ей самой
    открыть кабинет после перехода по ссылке из письма (в т.ч. в другой вкладке).
    """
    def status(verified: bool, redirect: str = ""):
        response = jsonify({"verified": verified, "redirect": redirect})
        response.headers["Cache-Control"] = "no-store"
        return response

    pending = normalize_email(session.get("verify_email") or "")
    current = auth.current_user()
    if pending:
        user = db.get_user_by_email(pending)
        if not user or user.get("is_banned") or not user.get("email_verified", 1):
            return status(False)
        if current:
            if int(current["id"]) == int(user["id"]):
                session.pop("verify_email", None)
                return status(True, url_for("account.dashboard"))
            return status(True, url_for("auth.login"))
        session.pop("verify_email", None)
        # Подтверждение e-mail само по себе не является входом: письмо могло
        # прийти на чужой/известный адрес. В исходной вкладке после подтверждения
        # в другом браузере показываем страницу входа, а не создаём сессию.
        return status(True, url_for("auth.login"))
    if current and current.get("email_verified", 1) and not current.get("is_banned"):
        return status(True, url_for("account.dashboard"))
    return status(False)


@bp.post("/logout")
@auth.login_required
def logout():
    auth.logout_user()
    flash("Вы вышли из аккаунта.", "success")
    return redirect(url_for("public.index"))
