from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def test_admin_can_set_key_duration_with_unit(app, client, monkeypatch, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "duration-admin@test.local")
    owner = db.get_user_by_email("duration-admin@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    target, _ = db.create_user(
        "duration@test.local", "unused-hash", name="Duration", username="duration"
    )
    key_id = db.create_key(
        user_id=int(target["id"]),
        host_id=host_id,
        client_uuid="duration-uuid",
        sub_token="duration-token",
        email="duration@test.local",
        expiry_at="2030-01-01T00:00:00+00:00",
        plan_id=plan_id,
    )
    monkeypatch.setattr(
        "shopweb.xui.upsert_client",
        lambda *args, **kwargs: {"uuid": "duration-uuid", "sub_token": "duration-token"},
    )
    before = datetime.now(timezone.utc)
    response = client.post(
        f"/admin/keys/{key_id}/expiry",
        data={"duration": "30h"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    key = db.get_key(key_id)
    expiry = datetime.fromisoformat(key["expiry_at"])
    expected = before + timedelta(hours=30)
    assert abs((expiry - expected).total_seconds()) < 120

    page = client.get("/admin/keys").get_data(as_text=True)
    assert "30h / 5d / 1m / 1g / 0" in page
    assert "1gb / 1tb / 0" in page
    assert "h — часы" not in page
    assert "Принудительно" not in page
    assert "Снять срок" not in page


def test_admin_can_set_key_traffic(app, client, monkeypatch, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "traffic-admin@test.local")
    owner = db.get_user_by_email("traffic-admin@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    target, _ = db.create_user(
        "traffic@test.local", "unused-hash", name="Traffic", username="traffic_user"
    )
    key_id = db.create_key(
        user_id=int(target["id"]),
        host_id=host_id,
        client_uuid="traffic-uuid",
        sub_token="traffic-token",
        email="traffic@test.local",
        expiry_at="2030-01-01T00:00:00+00:00",
        plan_id=plan_id,
    )
    sent = []
    monkeypatch.setattr(
        "shopweb.xui.upsert_client",
        lambda *args, **kwargs: sent.append(kwargs)
        or {"uuid": "traffic-uuid", "sub_token": "traffic-token"},
    )
    response = client.post(
        f"/admin/keys/{key_id}/traffic",
        data={"traffic": "1tb"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_key(key_id)["traffic_limit_gb"] == 1024
    assert sent[-1]["traffic_limit_gb"] == 1024

    client.post(f"/admin/keys/{key_id}/traffic", data={"traffic": "0"})
    assert db.get_key(key_id)["traffic_limit_gb"] == 0

