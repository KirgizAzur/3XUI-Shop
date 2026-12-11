from __future__ import annotations

from conftest import register

from shopweb import db


def test_admin_can_grant_subscription(app, client, monkeypatch, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "grantadmin@test.local")
    owner = db.get_user_by_email("grantadmin@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    target, _ = db.create_user(
        "gift@test.local",
        "unused-password-hash",
        name="Gift User",
        username="giftuser",
    )

    from shopweb import provisioning

    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: {"uuid": "gift-uuid", "sub_token": "gift-sub"},
    )
    detail = client.get(f"/admin/users/{target['id']}").get_data(as_text=True)
    assert "Выдать подписку" in detail
    response = client.post(
        f"/admin/users/{target['id']}/grant",
        data={"plan_id": plan_id},
        follow_redirects=True,
    )
    assert response.status_code == 200
    keys = db.user_keys(int(target["id"]))
    assert len(keys) == 1
    orders = db.user_orders(int(target["id"]), 10)
    assert orders and orders[0]["status"] == "completed"
    assert float(orders[0]["total"]) == 0
