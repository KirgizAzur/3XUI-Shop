from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def test_new_subscription_button_hidden_without_keys(client):
    register(client, "nokeys@test.local")
    page = client.get("/account/subscriptions").get_data(as_text=True)
    assert "Новая подписка" not in page
    assert "Выбрать тариф" in page


def test_unpaid_order_expires_after_ten_minutes(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "timeout@test.local")
    user = db.get_user_by_email("timeout@test.local")
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        plan_id=plan_id,
        host_id=host_id,
        months=1,
        duration_value=1,
        duration_unit="month",
        amount=100,
        discount=0,
        total=100,
        email=user["email"],
        payment_method="yookassa",
        status="created",
    )
    old = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(timespec="seconds")
    with db.connect() as conn:
        conn.execute("UPDATE orders SET created_at = ? WHERE id = ?", (old, order["id"]))
    status = client.get(
        f"/account/order/{order['public_id']}/status"
    ).get_json()
    assert status["status"] == "cancelled"
    assert "истекло" in status["error"]
    page = client.get(f"/account/order/{order['public_id']}").get_data(as_text=True)
    assert "Время оплаты истекло" in page
    assert "Ссылка на оплату действует 10 минут" not in page
