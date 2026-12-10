"""Регистрация, вход и выход."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .. import auth, db
from ..auth import rate_limit
from ..utils import normalize_email, safe_next, valid_email

bp = Blueprint("auth", __name__)


def _first_user_hint() -> bool:
    return db.count_users() == 0


@bp.route("/register", methods=["GET", "POST"])
def register():
    if auth.current_user():
        return redirect(url_for("account.dashboard"))
    if db.get_setting("registration_enabled", "1") != "1":
        return render_template("auth/register_closed.html"), 403

    next_url = safe_next(request.values.get("next"), "/account?welcome=1")
    ref_code = (request.values.get("ref") or "").strip()

    if request.method == "POST":
        if not rate_limit(f"register:{auth.client_ip()}", 8, 3600):
            flash("Слишком много попыток регистрации. Попробуйте через час.", "danger")
            return render_template("auth/register.html", next_url=next_url, ref_code=ref_code), 429

        name = (request.form.get("name") or "").strip()
        email = normalize_email(request.form.get("email") or "")
        password = request.form.get("password") or ""
        password2 = request.form.get("password2") or ""
        terms = request.form.get("terms") == "on"
        website = (request.form.get("website") or "").strip()

        errors: list[str] = []
        if website:
            errors.append("Не удалось создать аккаунт")
        if not valid_email(email):
            errors.append("Укажите корректный e-mail")
        if len(name) > 80:
            errors.append("Имя слишком длинное")
        if password != password2:
            errors.append("Пароли не совпадают")
        errors.extend(auth.password_problems(password))
        if not terms:
            errors.append("Подтвердите согласие с условиями")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "auth/register.html", next_url=next_url, ref_code=ref_code,
                form={"name": name, "email": email},
            ), 400

        user, first_admin = db.create_user(
            email=email,
            password_hash=auth.hash_password(password),
            name=name,
            referred_by_code=ref_code,
        )
        if not user:
            flash("Аккаунт с таким e-mail уже существует", "danger")
            return render_template(
                "auth/register.html", next_url=next_url, ref_code=ref_code,
                form={"name": name, "email": email},
            ), 409

        auth.login_user(user)
        if first_admin:
            flash("Вы зарегистрированы первым — вам выдан доступ администратора.", "success")
            return redirect(url_for("admin.dashboard"))
        flash("Аккаунт создан. Добро пожаловать!", "success")
        return redirect(safe_next(request.form.get("next"), "/account?welcome=1"))

    return render_template(
        "auth/register.html",
        next_url=next_url,
        ref_code=ref_code,
        first_user=_first_user_hint(),
    )


@bp.route("/login", methods=["GET", "POST"])
def login():
    if auth.current_user():
        return redirect(url_for("account.dashboard"))
    next_url = safe_next(request.values.get("next"), "/account")
    if request.args.get("banned"):
        flash("Аккаунт заблокирован. Обратитесь в поддержку.", "danger")

    if request.method == "POST":
        email = normalize_email(request.form.get("email") or "")
        password = request.form.get("password") or ""
        remember = request.form.get("remember") == "on"

        if not rate_limit(f"login:{auth.client_ip()}", 12, 900) or not rate_limit(
            f"login-email:{email}", 6, 900
        ):
            flash("Слишком много попыток входа. Подождите 15 минут.", "danger")
            return render_template("auth/login.html", next_url=next_url, email=email), 429

        user = db.get_user_by_email(email)
        if not user or not auth.verify_password(user["password_hash"], password):
            flash("Неверный e-mail или пароль", "danger")
            return render_template("auth/login.html", next_url=next_url, email=email), 401
        if user.get("is_banned"):
            flash("Аккаунт заблокирован. Обратитесь в поддержку.", "danger")
            return render_template("auth/login.html", next_url=next_url, email=email), 403

        auth.login_user(user, remember=remember)
        db.touch_login(int(user["id"]))
        flash("С возвращением!", "success")
        if user.get("is_admin"):
            return redirect(safe_next(request.form.get("next"), "/admin"))
        return redirect(safe_next(request.form.get("next"), "/account"))

    return render_template("auth/login.html", next_url=next_url, email="")


@bp.get("/forgot")
def forgot():
    return render_template(
        "auth/forgot.html",
        support_email=db.get_setting("support_email", ""),
        support_telegram=db.get_setting("support_telegram", ""),
    )


@bp.post("/logout")
@auth.login_required
def logout():
    auth.logout_user()
    flash("Вы вышли из аккаунта.", "success")
    return redirect(url_for("public.index"))
