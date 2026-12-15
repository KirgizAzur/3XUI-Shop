from __future__ import annotations

import re

from conftest import register, wait_for_order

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
    assert "Пароль будет показан здесь" not in detail
    assert "Будет создана подписка без списания денег" not in detail
    token_match = re.search(r'name="grant_token" value="([^"]+)"', detail)
    assert token_match, "grant token missing"
    grant_token = token_match.group(1)
    response = client.post(
        f"/admin/users/{target['id']}/grant",
        data={"plan_id": plan_id, "grant_token": grant_token},
        follow_redirects=True,
    )
    assert response.status_code == 200
    orders = db.user_orders(int(target["id"]), 10)
    assert orders
    order = wait_for_order(int(orders[0]["id"]))
    assert order["status"] == "completed"
    keys = db.user_keys(int(target["id"]))
    assert len(keys) == 1
    assert order["status"] == "completed"
    assert float(order["total"]) == 0

    # Повторная отправка той же формы не создаёт второй ключ/заказ.
    repeated = client.post(
        f"/admin/users/{target['id']}/grant",
        data={"plan_id": plan_id, "grant_token": grant_token},
        follow_redirects=True,
    )
    assert repeated.status_code == 200
    assert len(db.user_orders(int(target["id"]), 10)) == 1
    assert len(db.user_keys(int(target["id"]))) == 1
