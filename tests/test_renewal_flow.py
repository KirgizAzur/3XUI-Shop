from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def _create_key(user_id: int, host_id: int, plan_id: int) -> int:
    expiry = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
    return db.create_key(
        user_id=user_id,
        host_id=host_id,
        client_uuid="renew-uuid",
        sub_token="renew-token",
        email="renew@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )


def test_renew_button_redirects_to_checkout(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "renew@test.local")
    user = db.get_user_by_email("renew@test.local")
    key_id = _create_key(int(user["id"]), host_id, plan_id)
    response = client.get(f"/account/subscriptions/{key_id}/renew")
    assert response.status_code == 302
    assert f"/account/checkout/{plan_id}" in response.headers["Location"]
    assert f"key_id={key_id}" in response.headers["Location"]


def test_subscription_page_has_no_extend_block(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "noextend@test.local")
    user = db.get_user_by_email("noextend@test.local")
    key_id = _create_key(int(user["id"]), host_id, plan_id)
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Продлить текущий тариф" not in page
