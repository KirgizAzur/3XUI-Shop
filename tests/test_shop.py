from __future__ import annotations

import pytest
from conftest import checkout_token, register

from shopweb import db, provisioning


def fake_provision(order: dict) -> dict:
    """Имитация успешной выдачи без панели 3x-ui."""
    key_id = db.create_key(
        user_id=int(order["user_id"]),
        host_id=int(order["host_id"]),
        client_uuid="uuid-" + order["public_id"],
        sub_token="token-" + order["public_id"],
        email=f"{order['public_id']}@test.local",
        expiry_at="2030-01-01T00:00:00+00:00",
    )
    return {"ok": True, "key_id": key_id}


@pytest.fixture()
def user_client(app, client, host_with_plan, monkeypatch):
    monkeypatch.setattr(provisioning, "provision_purchase", fake_provision)
    db.set_setting("manual_enabled", "1")
    register(client)
    host_id, plan_id = host_with_plan
    return client, host_id, plan_id


def test_balance_purchase_creates_completed_order(user_client):
    client, host_id, plan_id = user_client
    user = db.get_user_by_email("user@test.local")
    db.adjust_balance(user["id"], 1000)

    r = client.post(
        f"/account/checkout/{plan_id}",
        data={"payment_method": "balance", "email": user["email"], "promo_code": "", "checkout_token": checkout_token(client, plan_id)},
        follow_redirects=True,
    )
    assert r.status_code == 200
    orders = db.user_orders(user["id"])
    assert orders and orders[0]["status"] == "completed"
    assert db.get_user(user["id"])["balance"] == 701.0
    assert len(db.user_keys(user["id"])) == 1


def test_promo_discount_applied(user_client):
    client, host_id, plan_id = user_client
    user = db.get_user_by_email("user@test.local")
    db.adjust_balance(user["id"], 1000)
    assert db.create_promo("SAVE10", "percent", 10, None, 1, None)

    client.post(
        f"/account/checkout/{plan_id}",
        data={"payment_method": "balance", "email": user["email"], "promo_code": "SAVE10", "checkout_token": checkout_token(client, plan_id)},
        follow_redirects=True,
    )
    order = db.user_orders(user["id"])[0]
    assert order["discount"] == 29.9
    assert order["total"] == 269.1
    assert db.get_user(user["id"])["balance"] == 730.9
    promo = db.get_promo("SAVE10")
    assert promo["used_count"] == 1


def test_manual_order_and_admin_confirmation(user_client):
    client, host_id, plan_id = user_client
    user = db.get_user_by_email("user@test.local")
    r = client.post(
        f"/account/checkout/{plan_id}",
        data={"payment_method": "manual", "email": user["email"], "promo_code": "", "checkout_token": checkout_token(client, plan_id)},
        follow_redirects=True,
    )
    assert r.status_code == 200
    order = db.user_orders(user["id"])[0]
    assert order["status"] == "awaiting_payment"

    client.post(f"/account/order/{order['public_id']}/i-paid", follow_redirects=True)
    assert db.get_order(order["id"])["status"] == "awaiting_confirmation"

    # Админ подтверждает оплату
    admin = db.get_user_by_email("user@test.local")
    db.update_user(admin["id"], is_admin=1)
    r = client.post(f"/admin/orders/{order['id']}/mark-paid", follow_redirects=True)
    assert r.status_code == 200
    assert db.get_order(order["id"])["status"] == "completed"


def test_plan_cta_goes_to_checkout_for_logged_in_user(app, client, host_with_plan):
    _host_id, plan_id = host_with_plan
    register(client, "cta@test.local")
    response = client.get("/tariffs")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert f'href="/account/checkout/{plan_id}"' in html
    assert f'/register?next=/account/checkout/{plan_id}' not in html


def test_extend_plan_same_host_validation(user_client):
    client, host_id, plan_id = user_client
    user = db.get_user_by_email("user@test.local")
    key_id = db.create_key(
        user_id=user["id"], host_id=host_id, client_uuid="uuid-ext",
        sub_token="sub-ext", email="extend@test.local",
        expiry_at="2030-01-01T00:00:00+00:00",
    )
    other_host = db.create_host("Other", "https://other:2053", "t", "2")
    other_plan = db.create_plan(other_host, "1 месяц", 1, 100)
    r = client.post(
        f"/account/checkout/{other_plan}",
        data={"payment_method": "manual", "email": user["email"], "key_id": str(key_id), "checkout_token": checkout_token(client, plan_id)},
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert db.get_user(user["id"])["email"] == "user@test.local"
    # заказ не создан из-за несовпадения сервера
    assert all(o["plan_id"] != other_plan for o in db.user_orders(user["id"]))
