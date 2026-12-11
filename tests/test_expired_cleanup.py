from __future__ import annotations

from datetime import datetime, timedelta, timezone

from shopweb import db, provisioning


def _expired_key(user_id: int, host_id: int, plan_id: int, age_hours: int) -> int:
    expiry = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat(
        timespec="seconds"
    )
    return db.create_key(
        user_id=user_id,
        host_id=host_id,
        client_uuid=f"expired-{user_id}-{age_hours}",
        sub_token=f"expired-{user_id}-{age_hours}",
        email=f"expired-{user_id}-{age_hours}@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )


def test_expired_keys_are_deleted_after_24_hours(app, monkeypatch, host_with_plan):
    host_id, plan_id = host_with_plan
    user, _ = db.create_user(
        "cleanup@test.local", "unused-hash", name="Cleanup", username="cleanup"
    )
    old_key = _expired_key(int(user["id"]), host_id, plan_id, 25)
    recent_key = _expired_key(int(user["id"]), host_id, plan_id, 23)
    deleted_clients = []

    monkeypatch.setattr(
        "shopweb.xui.delete_client",
        lambda host, email, uuid="": deleted_clients.append(email) or True,
    )
    result = provisioning.cleanup_expired_keys()
    assert result["deleted"] == 1
    assert db.get_key(old_key) is None
    assert db.get_key(recent_key) is not None
    assert deleted_clients == [f"expired-{user['id']}-25@test.local"]
