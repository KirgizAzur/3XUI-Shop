from __future__ import annotations

import hashlib
import hmac
import time

from conftest import login, register

from shopweb import db, email_service


def _tg_query(token: str, **overrides) -> dict[str, str]:
    data = {
        "id": "555000111",
        "first_name": "Иван",
        "last_name": "Тестов",
        "username": "tg_tester",
        "auth_date": str(int(time.time())),
        **overrides,
    }
    check = "\n".join(f"{key}={data[key]}" for key in sorted(data))
    secret = hashlib.sha256(token.encode()).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return data


def _enable_telegram(token: str = "123456:TEST-TOKEN") -> None:
    db.set_settings({
        "telegram_login_enabled": "1",
        "telegram_bot_token": token,
        "telegram_bot_username": "test_shop_bot",
    })


def test_login_by_username(app, client):
    register(client, "byname@test.local")
    client.post("/logout")
    r = client.post(
        "/login",
        data={"login": "byname", "password": "StrongPass1"},
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert "Личный кабинет" in r.get_data(as_text=True) or "Обзор" in r.get_data(as_text=True)


def test_registration_requires_unique_username(app, client):
    register(client, "one@test.local", username="shared_login")
    client.post("/logout")
    r = register(client, "two@test.local", username="shared_login")
    assert r.status_code == 409


def test_telegram_login_creates_account(app, client):
    _enable_telegram()
    token = db.get_setting("telegram_bot_token")
    r = client.get("/auth/telegram", query_string=_tg_query(token), follow_redirects=True)
    assert r.status_code == 200
    user = db.get_user_by_telegram_id(555000111)
    assert user is not None
    assert user["username"] == "tg_tester"
    assert user["has_password"] == 0
    assert user["is_admin"] == 1


def test_telegram_bad_hash_rejected(app, client):
    _enable_telegram()
    query = _tg_query("wrong-token")
    r = client.get("/auth/telegram", query_string=query, follow_redirects=True)
    assert r.status_code == 200
    assert db.get_user_by_telegram_id(555000111) is None
    assert "Неверная подпись Telegram" in r.get_data(as_text=True)


def test_telegram_link_existing_account(app, client):
    register(client, "link@test.local")
    _enable_telegram()
    token = db.get_setting("telegram_bot_token")
    user = db.get_user_by_email("link@test.local")
    from shopweb.views.auth_views import _telegram_link_serializer

    with app.app_context():
        link_token = _telegram_link_serializer().dumps(user["id"])
    r = client.get(
        f"/auth/telegram/link/{link_token}",
        query_string=_tg_query(token, id="777000222", username="linked_user"),
        follow_redirects=True,
    )
    assert r.status_code == 200
    user = db.get_user_by_email("link@test.local")
    assert user["telegram_id"] == 777000222
    assert user["telegram_username"] == "linked_user"


def test_profile_shows_telegram_link_widget(app, client):
    register(client, "linkwidget@test.local")
    _enable_telegram()
    response = client.get("/account/profile")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "data-auth-url=" in html
    assert "/auth/telegram/link/" in html


def test_password_reset_flow(app, client):
    register(client, "reset@test.local")
    user = db.get_user_by_email("reset@test.local")
    client.post("/logout")
    raw = "reset-token-0123456789"
    db.create_password_reset(user["id"], hashlib.sha256(raw.encode()).hexdigest(), 60)
    r = client.post(
        f"/reset/{raw}",
        data={"password": "NewStrongPass3", "password2": "NewStrongPass3"},
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert login(client, "reset@test.local", "NewStrongPass3").status_code == 200
    client.post("/logout")
    assert login(client, "reset@test.local", "StrongPass1").status_code == 401


def test_forgot_without_smtp_does_not_crash(app, client):
    register(client, "nosmtp@test.local")
    client.post("/logout")
    r = client.post(
        "/forgot", data={"email": "nosmtp@test.local"}, follow_redirects=True
    )
    assert r.status_code == 200
    assert "не настроена" in r.get_data(as_text=True)


def test_forgot_sends_email_when_smtp_configured(app, client, monkeypatch):
    register(client, "mail@test.local")
    client.post("/logout")
    db.set_settings({
        "smtp_host": "smtp.test.local",
        "smtp_from": "shop@test.local",
    })
    sent: dict[str, str] = {}

    def fake_send(to_email: str, reset_url: str) -> bool:
        sent["to"] = to_email
        sent["url"] = reset_url
        return True

    monkeypatch.setattr(email_service, "send_password_reset", fake_send)
    r = client.post(
        "/forgot", data={"email": "mail@test.local"}, follow_redirects=True
    )
    assert r.status_code == 200
    assert sent["to"] == "mail@test.local"
    assert "/reset/" in sent["url"]


def test_forgot_email_link_uses_base_path(app, client, monkeypatch):
    register(client, "prefixmail@test.local")
    client.post("/logout")
    db.set_settings({
        "smtp_host": "smtp.test.local",
        "smtp_from": "shop@test.local",
    })
    sent: dict[str, str] = {}

    def fake_send(to_email: str, reset_url: str) -> bool:
        sent["url"] = reset_url
        return True

    monkeypatch.setattr(email_service, "send_password_reset", fake_send)
    client.post(
        "/forgot",
        data={"email": "prefixmail@test.local"},
        headers={
            "X-Forwarded-Prefix": "/shop",
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "shop.test",
        },
    )
    assert sent["url"].startswith("https://shop.test/shop/reset/")
