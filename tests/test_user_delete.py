from __future__ import annotations

import sqlite3

from conftest import register

from shopweb import db


def _create_plain_user(email: str, username: str, referred_by_code: str = ""):
    user, _ = db.create_user(
        email,
        "unused-password-hash",
        name=username,
        username=username,
        referred_by_code=referred_by_code,
    )
    assert user
    return user


def test_admin_can_delete_user_and_related_data(app, client, monkeypatch, host_with_plan):
    register(client, "owner@test.local")
    host_id, _plan_id = host_with_plan
    target = _create_plain_user("delete@test.local", "deleteme")
    invitee = _create_plain_user(
        "invitee@test.local", "invitee", target["referral_code"]
    )
    key_id = db.create_key(
        int(target["id"]), host_id, "uuid-delete", "sub-delete", "delete-client@local",
        "2030-01-01T00:00:00+00:00",
    )
    order = db.create_order(
        user_id=int(target["id"]), kind="purchase", amount=20, discount=0,
        total=20, key_id=key_id, status="completed",
    )
    assert order
    detail = client.get(f"/admin/users/{target['id']}").get_data(as_text=True)
    assert "data-account-delete-form" in detail
    assert "data-account-delete-confirm" in detail
    assert ">Отмена<" in detail
    assert "Принудительное удаление" not in detail
    assert "Удалить, даже если" not in detail

    from shopweb.views import admin as admin_views
    monkeypatch.setattr(admin_views.xui, "delete_client", lambda *args, **kwargs: True)
    response = client.post(
        f"/admin/users/{target['id']}/delete",
        data={"confirm": "yes"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_user(int(target["id"])) is None
    assert db.get_user(int(invitee["id"]))["referred_by"] is None
    with sqlite3.connect(db.DB_PATH) as conn:
        assert conn.execute("SELECT COUNT(*) FROM vpn_keys WHERE user_id = ?", (target["id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM orders WHERE user_id = ?", (target["id"],)).fetchone()[0] == 0


def test_admin_cannot_delete_own_account(app, client):
    register(client, "self@test.local")
    owner = db.get_user_by_email("self@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    owner = db.get_user(int(owner["id"]))
    response = client.post(
        f"/admin/users/{owner['id']}/delete",
        data={"confirm": "yes"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Нельзя удалить свой собственный аккаунт" in response.get_data(as_text=True)
    assert db.get_user(int(owner["id"])) is not None


def test_admin_delete_aborts_when_panel_client_not_removed(
    app, client, monkeypatch, host_with_plan
):
    register(client, "panelfailadmin@test.local")
    host_id, _plan_id = host_with_plan
    target = _create_plain_user("panelfail@test.local", "panelfail")
    db.create_key(
        int(target["id"]), host_id, "uuid-panelfail", "sub-panelfail",
        "panelfail-client@local", "2030-01-01T00:00:00+00:00",
    )
    from shopweb.views import admin as admin_views
    monkeypatch.setattr(admin_views.xui, "delete_client", lambda *args, **kwargs: False)
    response = client.post(
        f"/admin/users/{target['id']}/delete",
        data={"confirm": "yes", "force": "yes"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_user(int(target["id"])) is not None
    assert "Аккаунт не удалён" in response.get_data(as_text=True)
    assert "принудительное удаление" not in response.get_data(as_text=True).lower()
