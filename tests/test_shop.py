from __future__ import annotations

import re
import threading
import time

import pytest
from conftest import checkout_token, register, wait_for_order

from shopweb import config, db, provisioning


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
    assert orders
    order = wait_for_order(int(orders[0]["id"]))
    assert order["status"] == "completed"
    assert db.get_user(user["id"])["balance"] == 701.0
    assert len(db.user_keys(user["id"])) == 1


def test_balance_purchase_refunds_when_background_provision_fails(user_client, monkeypatch):
    client, host_id, plan_id = user_client
    user = db.get_user_by_email("user@test.local")
    db.adjust_balance(user["id"], 1000)
    monkeypatch.setattr(
        provisioning,
        "provision_purchase",
        lambda order: {"ok": False, "error": "Панель недоступна"},
    )

    response = client.post(
        f"/account/checkout/{plan_id}",
        data={
            "payment_method": "balance",
            "email": user["email"],
            "promo_code": "",
            "checkout_token": checkout_token(client, plan_id),
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    order = wait_for_order(int(db.user_orders(user["id"])[0]["id"]))
    assert order["status"] == "failed"
    assert "Средства возвращены на баланс" in (order["error"] or "")
    assert db.get_user(user["id"])["balance"] == 1000.0
    assert db.user_keys(user["id"]) == []


def test_balance_checkout_returns_before_slow_panel_write(user_client, monkeypatch):
    client, host_id, plan_id = user_client
    user = db.get_user_by_email("user@test.local")
    db.adjust_balance(user["id"], 1000)
    started = threading.Event()
    release = threading.Event()

    def slow_provision(order):
        started.set()
        assert release.wait(5)
        return fake_provision(order)

    monkeypatch.setattr(provisioning, "provision_purchase", slow_provision)
    begin = time.monotonic()
    response = client.post(
        f"/account/checkout/{plan_id}",
        data={
            "payment_method": "balance",
            "email": user["email"],
            "promo_code": "",
            "checkout_token": checkout_token(client, plan_id),
        },
        follow_redirects=False,
    )
    elapsed = time.monotonic() - begin
    assert response.status_code == 302
    assert elapsed < 2.0
    assert started.wait(2.0)
    order = db.user_orders(user["id"])[0]
    assert order["status"] == "provisioning"
    release.set()
    assert wait_for_order(int(order["id"]))["status"] == "completed"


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
    order = wait_for_order(int(db.user_orders(user["id"])[0]["id"]))
    assert order["status"] == "completed"
    provisioning.wait_for_fulfillment_idle()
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
    assert wait_for_order(int(order["id"]))["status"] == "completed"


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


def test_no_limits_are_shown_as_unlimited(app, client, host_with_plan):
    host_id, _plan_id = host_with_plan
    register(client, "nolimits@test.local")
    user = db.get_user_by_email("nolimits@test.local")
    key_id = db.create_key(
        user_id=user["id"],
        host_id=host_id,
        client_uuid="nolimits-uuid",
        sub_token="nolimits-token",
        email="nolimits@test.local",
        expiry_at="2099-01-01T00:00:00+00:00",
    )
    listing = client.get("/account/subscriptions").get_data(as_text=True)
    assert "Трафик <b>Без лимита</b>" in listing
    assert "Устройства <b>Без лимита</b>" in listing
    detail = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Без лимита" in detail
    assert "Ограничения по трафику нет" in detail


def test_limited_key_shows_dash_when_usage_is_unavailable(app, client, host_with_plan, monkeypatch):
    host_id, _plan_id = host_with_plan
    register(client, "limited@test.local")
    user = db.get_user_by_email("limited@test.local")
    db.create_key(
        user_id=user["id"],
        host_id=host_id,
        client_uuid="limited-uuid",
        sub_token="limited-token",
        email="limited@test.local",
        expiry_at="2099-01-01T00:00:00+00:00",
        device_limit=5,
        traffic_limit_gb=50,
    )
    from shopweb.views import account as account_views

    monkeypatch.setattr(
        account_views,
        "_key_usage",
        lambda *args, **kwargs: (None, None, []),
    )
    listing = client.get("/account/subscriptions").get_data(as_text=True)
    assert "Трафик <b>—</b>" in listing
    assert "Устройства <b>— / 5</b>" in listing
    assert "Трафик <b>Без лимита</b>" not in listing


def test_pending_hwid_subscription_explains_activation(
    app, client, host_with_plan, monkeypatch
):
    host_id, _plan_id = host_with_plan
    register(client, "pendingui@test.local")
    user = db.get_user_by_email("pendingui@test.local")
    key_id = db.create_key(
        user_id=user["id"],
        host_id=host_id,
        client_uuid="pending-ui-uuid",
        sub_token="pending-ui-token",
        email="pendingui@test.local",
        expiry_at="2036-01-01T00:00:00+00:00",
        device_limit=1,
        device_limit_type="hwid",
        pending_activation=1,
        pending_months=1,
        pending_duration_value=30,
        pending_duration_unit="day",
    )
    from shopweb.views import account as account_views

    monkeypatch.setattr(
        account_views, "_key_usage", lambda *args, **kwargs: (None, None, [])
    )
    monkeypatch.setattr(account_views.xui, "client_hwids", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        account_views.xui,
        "client_traffic",
        lambda *args, **kwargs: {"up": 0, "down": 0, "lastOnline": 0, "lastSubFetch": 0},
    )
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Ждёт подключения" in page
    assert "Подписка ещё не активирована" in page
    assert "ещё не было загрузок в приложение" in page
    assert "X-HWID" in page
    assert "Karing" in page


def test_unlimited_traffic_page_shows_used_amount(
    app, client, host_with_plan, monkeypatch
):
    host_id, _plan_id = host_with_plan
    register(client, "usedtraffic@test.local")
    user = db.get_user_by_email("usedtraffic@test.local")
    key_id = db.create_key(
        user_id=user["id"],
        host_id=host_id,
        client_uuid="used-traffic-uuid",
        sub_token="used-traffic-token",
        email="usedtraffic@test.local",
        expiry_at="2099-01-01T00:00:00+00:00",
    )
    from shopweb.views import account as account_views

    monkeypatch.setattr(
        account_views, "_key_usage", lambda *args, **kwargs: (1.23, None, [])
    )
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Использовано 1.23 ГБ" in page
    assert "Ограничения по трафику нет" in page


def test_order_pages_poll_while_provisioning(app, client, host_with_plan):
    host_id, _plan_id = host_with_plan
    register(client, "polling@test.local")
    user = db.get_user_by_email("polling@test.local")
    order = db.create_order(
        user_id=user["id"],
        kind="purchase",
        host_id=host_id,
        months=1,
        amount=299.0,
        discount=0.0,
        total=299.0,
        payment_method="balance",
        status="provisioning",
    )
    user_page = client.get(f"/account/order/{order['public_id']}").get_data(as_text=True)
    assert "Выдаём подписку" in user_page
    assert "data-order-poll" in user_page
    assert 'data-poll-interval="2500"' in user_page

    db.update_user(user["id"], is_admin=1)
    admin_page = client.get(f"/admin/orders/{order['id']}").get_data(as_text=True)
    assert "Выдаём подписку" in admin_page
    assert "data-order-poll" in admin_page


def test_stale_checkout_form_does_not_duplicate_balance_purchase(app, user_client):
    client, host_id, plan_id = user_client
    user = db.get_user_by_email("user@test.local")
    db.adjust_balance(user["id"], 1000)

    page = client.get(f"/account/checkout/{plan_id}").get_data(as_text=True)
    token_match = re.search(r'name="checkout_token" value="([^"]+)"', page)
    assert token_match
    checkout_value = token_match.group(1)
    cookie_names = (
        app.config.get("SESSION_COOKIE_NAME", "session"),
        config.SESSION_COOKIE,
    )
    cookies = {}
    for name in cookie_names:
        cookie = client.get_cookie(name)
        assert cookie is not None, f"cookie {name} missing"
        cookies[name] = cookie

    form_data = {
        "payment_method": "balance",
        "email": user["email"],
        "promo_code": "",
        "checkout_token": checkout_value,
    }
    first = client.post(
        f"/account/checkout/{plan_id}", data=form_data, follow_redirects=False
    )
    assert first.status_code == 302
    orders = db.user_orders(user["id"])
    assert len(orders) == 1

    # Имитируем второй запрос из того же старого окна/вкладки: в cookie ещё
    # лежит тот же checkout_token, хотя первый заказ уже создан.
    stale = app.test_client()
    for name, cookie in cookies.items():
        stale.set_cookie(
            name, cookie.value, domain="localhost", path=cookie.path or "/"
        )
    second = stale.post(
        f"/account/checkout/{plan_id}", data=form_data, follow_redirects=False
    )
    assert second.status_code == 302
    assert orders[0]["public_id"] in second.headers["Location"]

    order = wait_for_order(int(orders[0]["id"]))
    assert order["status"] == "completed"
    assert len(db.user_orders(user["id"])) == 1
    assert db.get_user(user["id"])["balance"] == 701.0
    assert len(db.user_keys(user["id"])) == 1
