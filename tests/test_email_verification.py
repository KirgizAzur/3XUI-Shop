from __future__ import annotations

import hashlib

from conftest import login, register

from shopweb import db, email_service


def _configure_smtp(app, monkeypatch):
    db.set_settings({"smtp_host": "smtp.test.local", "smtp_from": "shop@test.local"})
    captured: list[dict] = []

    def fake_send(to_email, verify_url, *, purpose="register", ttl_minutes=1440):
        captured.append(
            {
                "to": to_email,
                "url": verify_url,
                "purpose": purpose,
                "ttl": ttl_minutes,
            }
        )
        return True

    monkeypatch.setattr(email_service, "send_email_verification", fake_send)
    return captured


def _token_from_url(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]


def test_first_admin_is_verified_without_email(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    response = register(client, "firstverify@test.local")
    assert response.status_code == 200
    user = db.get_user_by_email("firstverify@test.local")
    assert user is not None
    assert user["is_admin"] == 1
    assert user["email_verified"] == 1
    assert captured == []


def test_registration_requires_email_confirmation(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    register(client, "admin@test.local")
    client.post("/logout")

    response = register(client, "newuser@test.local")
    assert response.status_code == 200
    assert "Подтвердите e-mail" in response.get_data(as_text=True)
    assert db.get_user_by_email("newuser@test.local") is None
    assert db.count_users() == 1
    pending = db.get_pending_registration_by_email("newuser@test.local")
    assert pending is not None
    assert captured and captured[0]["to"] == "newuser@test.local"
    assert captured[0]["purpose"] == "register"
    assert "/verify-email/" in captured[0]["url"]

    # Until confirmation, login is blocked.
    client.post("/logout")
    login_page = login(client, "newuser@test.local").get_data(as_text=True)
    assert "Подтвердите e-mail" in login_page
    assert "Выйти" not in login_page

    token = _token_from_url(captured[0]["url"])
    assert "data-verify-poll" in response.get_data(as_text=True)
    verified = client.get(f"/verify-email/{token}", follow_redirects=True)
    assert verified.status_code == 200
    assert "E-mail подтверждён" in verified.get_data(as_text=True)
    assert "data-verify-done" in verified.get_data(as_text=True)
    user = db.get_user_by_email("newuser@test.local")
    assert user is not None
    assert user["email_verified"] == 1
    assert not user["is_admin"]
    assert db.get_pending_registration_by_email("newuser@test.local") is None
    # После подтверждения пользователь автоматически входит в аккаунт.
    assert client.get("/account/").status_code == 200


def test_verify_email_status_does_not_autologin_other_client(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    register(client, "polladmin@test.local")
    client.post("/logout")
    register(client, "polluser@test.local")
    assert client.get("/verify-email/status").get_json()["verified"] is False

    token = _token_from_url(captured[0]["url"])
    verifier = app.test_client()
    verified_page = verifier.get(f"/verify-email/{token}")
    assert verified_page.status_code == 200
    assert "E-mail подтверждён" in verified_page.get_data(as_text=True)
    assert db.get_user_by_email("polluser@test.local")["email_verified"] == 1

    # Подтверждение в другом браузере не должно создавать сессию в этой вкладке:
    # статус только сообщает об успехе и отправляет на страницу входа.
    status = client.get("/verify-email/status")
    data = status.get_json()
    assert data["verified"] is True
    assert data["redirect"].startswith("/login")
    assert status.headers["Cache-Control"] == "no-store"
    assert client.get("/account/").status_code == 302
    # В браузере, где была открыта ссылка из письма, вход остаётся.
    assert verifier.get("/account/").status_code == 200


def test_verify_email_status_cannot_login_as_existing_verified_user(
    app, client, monkeypatch
):
    _configure_smtp(app, monkeypatch)
    register(client, "victimadmin@test.local")
    client.post("/logout")

    attacker = app.test_client()
    attacker.post("/verify-email", data={"email": "victimadmin@test.local"})
    status = attacker.get("/verify-email/status")
    assert status.status_code == 200
    assert status.get_json()["verified"] is False
    assert attacker.get("/admin/").status_code == 302
    assert attacker.get("/account/").status_code == 302


def test_failed_verification_email_does_not_create_account(app, client, monkeypatch):
    _configure_smtp(app, monkeypatch)
    register(client, "failadmin@test.local")
    client.post("/logout")
    monkeypatch.setattr(
        email_service, "send_email_verification", lambda *args, **kwargs: False
    )
    response = register(client, "nosend@test.local")
    assert response.status_code == 200
    assert "Аккаунт пока не создан" in response.get_data(as_text=True)
    assert db.get_user_by_email("nosend@test.local") is None
    assert db.count_users() == 1
    assert db.get_pending_registration_by_email("nosend@test.local") is not None


def test_pending_registration_resend_replaces_token(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    register(client, "resendadmin@test.local")
    client.post("/logout")
    register(client, "resend@test.local")
    old_token = _token_from_url(captured[0]["url"])
    assert db.get_pending_registration_by_email("resend@test.local") is not None

    client.post(
        "/verify-email",
        data={"email": "resend@test.local"},
        follow_redirects=True,
    )
    assert len(captured) == 2
    new_token = _token_from_url(captured[-1]["url"])
    assert new_token != old_token

    old_link = client.get(f"/verify-email/{old_token}", follow_redirects=True)
    assert "недействительна или истекла" in old_link.get_data(as_text=True)
    assert db.get_user_by_email("resend@test.local") is None

    new_link = client.get(f"/verify-email/{new_token}", follow_redirects=True)
    assert "Аккаунт создан" in new_link.get_data(as_text=True)
    assert db.get_user_by_email("resend@test.local") is not None


def test_pending_username_is_reserved(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    register(client, "reserveadmin@test.local")
    client.post("/logout")
    register(client, "reserveone@test.local")
    assert len(captured) == 1

    response = register(client, "reservetwo@test.local", username="reserveone")
    assert response.status_code == 409
    assert "Этот логин уже занят" in response.get_data(as_text=True)
    assert len(captured) == 1
    assert db.get_pending_registration_by_email("reservetwo@test.local") is None


def test_invalid_verification_link_is_rejected(client):
    response = client.get("/verify-email/not-a-valid-token", follow_redirects=True)
    assert response.status_code == 200
    assert "недействительна или истекла" in response.get_data(as_text=True)


def test_email_change_requires_confirmation(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    register(client, "mailchange@test.local")
    user = db.get_user_by_email("mailchange@test.local")
    assert user is not None

    response = client.post(
        "/account/profile",
        data={
            "action": "profile",
            "username": user["username"],
            "email": "newmail@test.local",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "Ожидает подтверждения: newmail@test.local" in page
    current = db.get_user(int(user["id"]))
    assert current["email"] == "mailchange@test.local"
    assert captured and captured[0]["to"] == "newmail@test.local"
    assert captured[0]["purpose"] == "change"
    assert db.pending_email_change(int(user["id"]))["email"] == "newmail@test.local"

    token = _token_from_url(captured[0]["url"])
    verified = client.get(f"/verify-email/{token}", follow_redirects=True)
    assert verified.status_code == 200
    assert "E-mail изменён и подтверждён" in verified.get_data(as_text=True)
    updated = db.get_user(int(user["id"]))
    assert updated["email"] == "newmail@test.local"
    assert updated["email_verified"] == 1
    assert db.pending_email_change(int(user["id"])) is None


def test_email_change_can_be_cancelled_or_resent(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    register(client, "cancelmail@test.local")
    user = db.get_user_by_email("cancelmail@test.local")
    assert user is not None
    client.post(
        "/account/profile",
        data={
            "action": "profile",
            "username": user["username"],
            "email": "pending@test.local",
        },
        follow_redirects=True,
    )
    assert db.pending_email_change(int(user["id"])) is not None
    assert len(captured) == 1

    client.post(
        "/account/profile",
        data={"action": "resend_email_change"},
        follow_redirects=True,
    )
    assert len(captured) == 2
    assert captured[-1]["purpose"] == "change"
    assert captured[-1]["to"] == "pending@test.local"

    client.post(
        "/account/profile",
        data={"action": "cancel_email_change"},
        follow_redirects=True,
    )
    assert db.pending_email_change(int(user["id"])) is None
    assert db.get_user(int(user["id"]))["email"] == "cancelmail@test.local"


def test_admin_can_verify_email_manually(app, client):
    register(client, "verifyadmin@test.local")
    admin = db.get_user_by_email("verifyadmin@test.local")
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1)
    target, _ = db.create_user(
        "manualtarget@test.local", "hash", "Цель", email_verified=0
    )
    assert target is not None
    response = client.post(
        f"/admin/users/{target['id']}/verify-email",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_user(int(target["id"]))["email_verified"] == 1


def test_email_verification_token_is_single_use(app, client, monkeypatch):
    captured = _configure_smtp(app, monkeypatch)
    register(client, "onceadmin@test.local")
    client.post("/logout")
    register(client, "once@test.local")
    token = _token_from_url(captured[0]["url"])
    with db.connect() as conn:
        rows = conn.execute("SELECT token_hash FROM pending_registrations").fetchall()
    assert rows
    assert all(row["token_hash"] != token for row in rows)
    assert any(
        row["token_hash"] == hashlib.sha256(token.encode()).hexdigest() for row in rows
    )
    first_use = client.get(f"/verify-email/{token}")
    assert first_use.status_code == 200
    assert "E-mail подтверждён" in first_use.get_data(as_text=True)
    reused = client.get(f"/verify-email/{token}", follow_redirects=True)
    assert "недействительна или истекла" in reused.get_data(as_text=True)
