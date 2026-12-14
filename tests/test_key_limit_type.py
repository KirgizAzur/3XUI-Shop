from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db, xui


def test_admin_can_switch_key_limit_type(app, client, host_with_plan, monkeypatch):
    host_id, plan_id = host_with_plan
    register(client, "limitadmin@test.local")
    admin = db.get_user_by_email("limitadmin@test.local")
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1)
    user, _ = db.create_user("limitowner@test.local", "hash", "Владелец")
    assert user is not None
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    key_id = db.create_key(
        int(user["id"]),
        host_id,
        "limit-uuid",
        "limit-token",
        "limitowner@test.local",
        expiry,
        device_limit=3,
        plan_id=plan_id,
    )
    calls: list[dict] = []
    monkeypatch.setattr(xui, "upsert_client", lambda *args, **kwargs: calls.append(kwargs) or {})

    response = client.post(
        f"/admin/keys/{key_id}/limit-type",
        data={"device_limit_type": "hwid"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_key(key_id)["device_limit_type"] == "hwid"
    assert calls and calls[0]["device_limit_type"] == "hwid"
    assert calls[0]["device_limit"] == 3

    response = client.post(
        f"/admin/keys/{key_id}/limit-type",
        data={"device_limit_type": "ip"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_key(key_id)["device_limit_type"] == "ip"
