"""Аутентификация: пароли, серверные сессии, CSRF-помощники, лимиты."""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from functools import wraps

from flask import g, redirect, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import config, db, notifications
from .utils import safe_next


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return check_password_hash(password_hash, password)
    except (ValueError, TypeError):
        return False


def password_problems(password: str) -> list[str]:
    problems: list[str] = []
    if len(password or "") < 8:
        problems.append("Пароль должен содержать минимум 8 символов")
    if len(password or "") > 200:
        problems.append("Пароль слишком длинный")
    if password and password.lower() == password and password.isalpha():
        problems.append("Добавьте цифры или заглавные буквы — так надёжнее")
    return problems


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def login_user(
    user: dict,
    remember: bool = True,
    notify: bool = True,
    device_hint: str = "",
) -> None:
    token = secrets.token_urlsafe(32)
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    user_agent = request.headers.get("User-Agent", "")
    db.delete_user_device_sessions(int(user["id"]), ip, user_agent)
    db.create_session(
        _token_hash(token),
        int(user["id"]),
        config.SESSION_DAYS,
        ip,
        user_agent,
    )
    # Значение cookie устанавливается в after_request; здесь используем g.
    g.new_session_token = token
    g.current_user = user
    if notify:
        if device_hint:
            notifications.notify_login(user, ip, user_agent, device_hint=device_hint)
        else:
            notifications.notify_login(user, ip, user_agent)


def set_session_cookie(response):
    token = getattr(g, "new_session_token", None)
    if token:
        response.set_cookie(
            config.SESSION_COOKIE,
            token,
            max_age=config.SESSION_DAYS * 86400,
            httponly=config.SESSION_COOKIE_HTTPONLY,
            secure=config.SESSION_COOKIE_SECURE,
            samesite=config.SESSION_COOKIE_SAMESITE,
            path="/",
        )
    return response


def clear_session_cookie(response):
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    return response


def logout_user() -> None:
    token = request.cookies.get(config.SESSION_COOKIE)
    if token:
        db.delete_session(_token_hash(token))
    g.current_user = None
    g.clear_session = True


def current_session_hash() -> str:
    token = request.cookies.get(config.SESSION_COOKIE)
    return _token_hash(token) if token else ""


def load_user() -> dict | None:
    if "current_user" in g:
        return g.current_user
    token = request.cookies.get(config.SESSION_COOKIE)
    user = None
    if token:
        row = db.get_session(_token_hash(token))
        if row:
            user = row
            if user.get("is_banned"):
                db.delete_session(_token_hash(token))
                g.clear_session = True
                user = None
    g.current_user = user
    return user


def current_user() -> dict | None:
    return load_user()


def is_admin(user: dict | None = None) -> bool:
    user = user or load_user()
    return bool(user and user.get("is_admin"))


def _next_path() -> str:
    path = request.full_path if request.method == "GET" else request.path
    if path.endswith("?"):
        path = path[:-1]
    return f"{request.script_root}{path}" if request.script_root else path


def login_required(view: Callable):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = load_user()
        if not user:
            return redirect(url_for("auth.login", next=_next_path()))
        if user.get("is_banned"):
            logout_user()
            return redirect(url_for("auth.login", banned="1"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view: Callable):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = load_user()
        if not user:
            return redirect(url_for("auth.login", next=_next_path()))
        if not user.get("is_admin"):
            from flask import abort

            abort(403)
        return view(*args, **kwargs)

    return wrapped


def redirect_next(default: str = "/account"):
    if request.method == "POST" and request.form.get("next"):
        return redirect(safe_next(request.form.get("next")))
    return redirect(safe_next(request.args.get("next"), default))


# ---------------------------------------------------------------------------
# Примитивный rate limit (in-memory, достаточно для одного процесса)
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_hits: dict[str, deque[float]] = defaultdict(deque)


def rate_limit(key: str, limit: int, window_seconds: int) -> bool:
    """True — запрос разрешён, False — лимит превышен."""
    now = time.time()
    key = key[:200]
    with _lock:
        bucket = _hits[key]
        while bucket and bucket[0] < now - window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        if len(_hits) > 5000:
            for old_key in list(_hits)[:1000]:
                _hits.pop(old_key, None)
        return True


def client_ip() -> str:
    # request.remote_addr уже учитывает настроенный ProxyFix.
    # X-Forwarded-For напрямую брать нельзя: первый hop подконтролен клиенту.
    return request.remote_addr or "unknown"
