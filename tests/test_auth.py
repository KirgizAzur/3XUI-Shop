from __future__ import annotations

from conftest import login, register

from shopweb import db, notifications


def test_first_user_is_admin_second_is_not(app, client):
    r = register(client, "first@test.local")
    assert r.status_code == 200
    first = db.get_user_by_email("first@test.local")
    assert first and first["is_admin"] == 1

    client.post("/logout", follow_redirects=True)
    register(client, "second@test.local")
    second = db.get_user_by_email("second@test.local")
    assert second and second["is_admin"] == 0


def test_login_and_admin_access(app, client):
    register(client, "boss@test.local")
    client.post("/logout")
    r = login(client, "boss@test.local")
    assert r.status_code == 200
    dashboard = client.get("/admin/")
    assert dashboard.status_code == 200
    html = dashboard.get_data(as_text=True)
    assert "Быстрый старт" in html
    assert "built-in method" not in html
    assert client.get("/admin/users").status_code == 200

    client.post("/logout")
    register(client, "plain@test.local")
    assert client.get("/admin/").status_code == 403


def test_duplicate_email_rejected(app, client):
    register(client, "dup@test.local")
    client.post("/logout")
    r = register(client, "dup@test.local")
    assert r.status_code == 409


def test_login_sends_telegram_notification(app, client, monkeypatch):
    register(client, "login-notify@test.local")
    user = db.get_user_by_email("login-notify@test.local")
    assert user is not None
    db.update_user(int(user["id"]), telegram_id=123456)
    client.post("/logout")
    captured: list[tuple] = []
    monkeypatch.setattr(
        notifications,
        "notify_login",
        lambda user, ip, ua: captured.append((user, ip, ua)),
    )
    assert login(client, "login-notify@test.local").status_code == 200
    assert captured
    assert captured[0][0]["id"] == user["id"]


def test_password_change_and_login(app, client):
    register(client, "pass@test.local")
    user = db.get_user_by_email("pass@test.local")
    r = client.post(
        "/account/profile",
        data={
            "action": "password",
            "current_password": "StrongPass1",
            "new_password": "NewStrongPass2",
            "new_password2": "NewStrongPass2",
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    client.post("/logout")
    assert login(client, "pass@test.local", "wrong").status_code == 401
    assert login(client, "pass@test.local", "NewStrongPass2").status_code == 200
    assert db.get_user(user["id"]) is not None
