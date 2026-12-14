from __future__ import annotations

import hashlib

from conftest import register

from shopweb import db, notifications


def test_profile_shows_sessions_and_can_logout_other(client):
    register(client, "sessions@test.local")
    owner = db.get_user_by_email("sessions@test.local")
    extra_hash = hashlib.sha256(b"extra-session").hexdigest()
    db.create_session(
        extra_hash,
        int(owner["id"]),
        30,
        "8.8.8.8",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36",
    )
    page = client.get("/account/profile").get_data(as_text=True)
    assert "Безопасность" in page
    assert "Chrome · Windows" in page
    assert "8.8.8.8" in page
    assert "Аккаунт создан" not in page
    assert "Последний вход" not in page
    assert "ID пользователя" not in page
    assert "Роль" not in page

    response = client.post(
        "/account/profile",
        data={"action": "logout_session", "session_id": extra_hash},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_session(extra_hash) is None


def test_profile_can_unlink_telegram_after_confirmation(client, monkeypatch):
    register(client, "unlink@test.local")
    owner = db.get_user_by_email("unlink@test.local")
    db.update_user(
        int(owner["id"]), telegram_id=123456789, telegram_username="unlink_me"
    )
    captured: dict[str, str] = {}
    monkeypatch.setattr(
        notifications,
        "notify_telegram_unlink_code",
        lambda user, code: captured.setdefault("code", code) or True,
    )
    page = client.get("/account/profile").get_data(as_text=True)
    assert "Отвязать" in page
    request_response = client.post(
        "/account/profile",
        data={"action": "request_unlink_telegram"},
        follow_redirects=True,
    )
    assert request_response.status_code == 200
    assert "Код из Telegram" in request_response.get_data(as_text=True)
    assert db.get_user(int(owner["id"]))["telegram_id"] == 123456789

    response = client.post(
        "/account/profile",
        data={"action": "confirm_unlink_telegram", "code": captured["code"]},
        follow_redirects=True,
    )
    assert response.status_code == 200
    updated = db.get_user(int(owner["id"]))
    assert updated["telegram_id"] is None
    assert updated["telegram_username"] == ""


def test_unlink_telegram_requires_password(client):
    register(client, "tgonly@test.local")
    owner = db.get_user_by_email("tgonly@test.local")
    db.update_user(
        int(owner["id"]),
        telegram_id=987654321,
        telegram_username="tg_only",
        has_password=0,
    )
    client.post("/account/profile", data={"action": "request_unlink_telegram"})
    updated = db.get_user(int(owner["id"]))
    assert updated["telegram_id"] == 987654321


def test_profile_telegram_block_has_no_notification_settings(client):
    register(client, "notgset@test.local")
    owner = db.get_user_by_email("notgset@test.local")
    db.update_user(
        int(owner["id"]), telegram_id=555000111, telegram_username="tg_settings"
    )
    page = client.get("/account/profile").get_data(as_text=True)
    assert 'class="card telegram-card"' in page
    assert "telegram-notify-form" not in page
    assert "telegram_notify" not in page
    assert "Сообщать в Telegram об окончании подписки за 24 часа" not in page
    assert ">Сохранить</button>" not in page
    css = client.get("/static/css/app.css").get_data(as_text=True)
    assert ".settings-grid > .telegram-card { align-self: start; }" in css
