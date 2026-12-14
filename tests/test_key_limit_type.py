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


def test_plan_limit_change_syncs_inherited_keys(app, client, host_with_plan, monkeypatch):
    host_id, plan_id = host_with_plan
    register(client, "planlimit@test.local")
    admin = db.get_user_by_email("planlimit@test.local")
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1)
    user, _ = db.create_user("planowner@test.local", "hash", "Владелец")
    assert user is not None
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    inherited_id = db.create_key(
        int(user["id"]), host_id, "inherit-uuid", "inherit-token",
        "planowner@test.local", expiry, device_limit=4, plan_id=plan_id,
    )
    explicit_id = db.create_key(
        int(user["id"]), host_id, "explicit-uuid", "explicit-token",
        "planowner2@test.local", expiry, device_limit=4, plan_id=plan_id,
        device_limit_type="ip",
    )
    calls: list[dict] = []
    monkeypatch.setattr(xui, "upsert_client", lambda *args, **kwargs: calls.append(kwargs) or {})
    response = client.post(
        f"/admin/plans/{plan_id}",
        data={
            "name": "Тестовый тариф",
            "duration_value": "1",
            "duration_unit": "month",
            "price": "299",
            "device_limit": "4",
            "device_limit_type": "hwid",
            "traffic_limit_gb": "50",
            "traffic_renewal_mode": "reset",
            "is_active": "on",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert calls and calls[0]["device_limit_type"] == "hwid"
    assert calls[0]["email"] == "planowner@test.local"
    assert db.get_key(inherited_id)["device_limit_type"] is None
    assert db.get_key(explicit_id)["device_limit_type"] == "ip"
    assert len(calls) == 1
