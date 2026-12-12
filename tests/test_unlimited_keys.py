from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def test_admin_can_make_key_unlimited(app, client, monkeypatch, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "unlimited-admin@test.local")
    owner = db.get_user_by_email("unlimited-admin@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    target, _ = db.create_user(
        "unlimited@test.local",
        "unused-password-hash",
        name="Unlimited",
        username="unlimited",
    )
    key_id = db.create_key(
        user_id=int(target["id"]),
        host_id=host_id,
        client_uuid="unlimited-uuid",
        sub_token="unlimited-token",
        email="unlimited@test.local",
        expiry_at=(datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds"),
        plan_id=plan_id,
        pending_activation=1,
        pending_months=1,
        pending_duration_value=1,
    )
    calls = []
    monkeypatch.setattr(
        "shopweb.xui.upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {
            "uuid": "unlimited-uuid",
            "sub_token": "unlimited-token",
        },
    )
    response = client.post(
        f"/admin/keys/{key_id}/expiry",
        data={"duration": "0"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    key = db.get_key(key_id)
    assert key["expiry_at"] == db.UNLIMITED_EXPIRY
    assert calls and calls[-1]["expiry_ms"] == 0
    keys = db.user_keys(int(target["id"]))
    assert keys[0]["is_unlimited"] is True
    assert keys[0]["time_left"] == "Бессрочно"
    assert "Бессрочно" in response.get_data(as_text=True)
