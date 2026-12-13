from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def test_subscription_card_shows_plan_and_code(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "identity@test.local")
    user = db.get_user_by_email("identity@test.local")
    assert user is not None
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    db.create_key(
        user_id=int(user["id"]),
        host_id=host_id,
        client_uuid="identity-uuid",
        sub_token="identity-token",
        email="identity@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )
    page = client.get("/account/subscriptions").get_data(as_text=True)
    assert "1 месяц" in page
    assert "KZ-" in page
    assert "Тариф: 1 месяц" in page
