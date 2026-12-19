from __future__ import annotations

from datetime import datetime, timezone

from conftest import register

from shopweb import db, pricing, provisioning


def test_tariff_duration_options_render_and_checkout_uses_selected(app, client, monkeypatch):
    host_id = db.create_host("Host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id,
        "Plus",
        1,
        100,
        duration_options=[
            {"value": 30, "unit": "day", "price": 100},
            {"value": 90, "unit": "day", "price": 250},
            {"value": 180, "unit": "day", "price": 450},
        ],
    )
    plan = db.get_plan(plan_id)
    assert [o["price"] for o in plan["price_options"]] == [100.0, 250.0, 450.0]

    register(client, "duration@test.local")
    user = db.get_user_by_email("duration@test.local")
    db.adjust_balance(int(user["id"]), 1000)
    monkeypatch.setattr(provisioning.xui, "upsert_client", lambda *a, **k: {"uuid": "x", "sub_token": "s"})

    page = client.get("/tariffs").get_data(as_text=True)
    assert "data-plan-duration-option" in page
    assert "30 дн" in page and "90 дн" in page and "180 дн" in page
    assert "option=1" in page and "option=2" in page

    selected = client.get(f"/account/checkout/{plan_id}?option=1").get_data(as_text=True)
    assert "90 дней" in selected
    assert "250 ₽" in selected
    assert 'name="option_index" value="1"' in selected
    with client.session_transaction() as sess:
        token = sess["checkout_token"]
    response = client.post(
        f"/account/checkout/{plan_id}",
        data={
            "checkout_token": token,
            "option_index": "1",
            "payment_method": "balance",
            "email": "duration@test.local",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/account/order/")
    provisioning.wait_for_fulfillment_idle()
    public_id = response.headers["Location"].rsplit("/", 1)[-1]
    order = db.get_order_by_public_id(public_id)
    assert order["status"] == "completed"
    assert order["amount"] == 250.0 and order["total"] == 250.0
    assert order["duration_value"] == 90 and order["duration_unit"] == "day"
    key = db.get_key(int(order["key_id"]))
    expiry = datetime.fromisoformat(key["expiry_at"])
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    days = (expiry - datetime.now(timezone.utc)).total_seconds() / 86400
    assert 88.5 < days < 90.5


def test_admin_plan_duration_rows_create_and_update(app, client):
    host_id = db.create_host("Host", "https://panel.test", "token", "1")
    register(client, "planrows@test.local")
    response = client.post(
        "/admin/plans",
        data={
            "host_id": str(host_id),
            "name": "Гибкий",
            "option_value": ["7", "30"],
            "option_unit": ["day", "day"],
            "option_price": ["40", "100"],
            "option_old_price": ["", "120"],
            "device_limit": "2",
            "device_limit_type": "ip",
            "traffic_limit_gb": "50",
            "is_active": "on",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    plans = db.list_plans(active_only=False)
    plan = [p for p in plans if p["name"] == "Гибкий"][0]
    assert [(o["value"], o["price"], o["old_price"]) for o in plan["price_options"]] == [
        (7, 40.0, None),
        (30, 100.0, 120.0),
    ]
    assert plan["price"] == 40.0
    page = client.get("/admin/plans").get_data(as_text=True)
    assert "Добавить срок" in page
    assert 'name="option_unit"' in page and 'value="30"' in page
    assert "7 дн — 40 ₽" in page

    response = client.post(
        f"/admin/plans/{plan['id']}",
        data={
            "host_id": str(host_id),
            "name": "Гибкий",
            "option_value": ["30", "90"],
            "option_unit": ["day", "day"],
            "option_price": ["100", "250"],
            "option_old_price": ["", ""],
            "device_limit": "2",
            "device_limit_type": "ip",
            "traffic_limit_gb": "50",
            "is_active": "on",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    updated = db.get_plan(plan["id"])
    assert [(o["value"], o["price"]) for o in updated["price_options"]] == [(30, 100.0), (90, 250.0)]
    assert updated["price"] == 100.0


def test_pricing_duration_helpers():
    plan = {
        "duration_options": '[{"value": 30, "unit": "day", "price": 100}, {"value": 90, "unit": "day", "price": 250}]'
    }
    options = pricing.plan_price_options(plan)
    assert [o["index"] for o in options] == [0, 1]
    assert options[0]["label"] == "30 дней"
    assert options[0]["per_day_text"] == "3,33 ₽ в день"
    assert options[1]["per_month"] == 83.33
    assert pricing.resolve_price_option({"price_options": options}, "1")[0] == 1
    assert pricing.resolve_price_option({"price_options": options}, "999")[0] == 0
    assert pricing.resolve_price_option(plan, None)[0] == 0
    # Старый тариф без списка сроков получает один вариант из базовых полей.
    legacy = pricing.plan_price_options({"months": 3, "price": 300, "duration_value": 3, "duration_unit": "month"})
    assert [(o["value"], o["unit"], o["price"]) for o in legacy] == [(3, "month", 300.0)]


def test_tariff_card_matches_shelbynet_layout(app, client):
    host_id = db.create_host("Host", "https://panel.test", "token", "1")
    db.create_plan(
        host_id,
        "Базовый",
        1,
        20,
        device_limit=1,
        device_limit_type="ip",
        traffic_limit_gb=50,
        start_on_first_use=1,
        duration_options=[
            {"value": 7, "unit": "day", "price": 20},
            {"value": 14, "unit": "day", "price": 35},
        ],
    )
    register(client, "card-layout@test.local")
    html = client.get("/tariffs").get_data(as_text=True)
    for needle in (
        "Базовый",
        "20 ₽",
        "за 7 дней",
        "2,85 ₽ в день",
        "Срок",
        ">7 дней</button>",
        ">14 дней</button>",
        "50 ГБ",
        "1 Устройство (IP)",
        "Старт после первого использования",
        "Выбрать тариф",
    ):
        assert needle in html, needle
    assert 'class="btn btn-soft btn-block plan-cta"' in html
    assert html.count('class="plan-spec"') == 2
    assert 'class="plan-spec-label"' not in html
    assert "Трафик" not in html
    assert "Включено в подписку" not in html
    assert 'class="plan-start"' in html
    assert '<span class="plan-start-tip" role="tooltip">Старт после первого использования</span>' in html
    assert "data-plan-duration-option" in html
    assert "option=1" in html
    # Весь блок длительностей на карточке — не больше четырёх кнопок.
    assert html.count("data-plan-duration-option") == 2


def test_admin_rejects_more_than_four_durations(app, client):
    host_id = db.create_host("Host", "https://panel.test", "token", "1")
    register(client, "plan-limit@test.local")
    five = {
        "host_id": str(host_id),
        "name": "Слишком много сроков",
        "option_value": ["1", "2", "3", "4", "5"],
        "option_unit": ["day", "day", "day", "day", "day"],
        "option_price": ["10", "20", "30", "40", "50"],
        "option_old_price": ["", "", "", "", ""],
        "device_limit": "1",
        "device_limit_type": "ip",
        "traffic_limit_gb": "50",
        "is_active": "on",
    }
    response = client.post("/admin/plans", data=five, follow_redirects=False)
    assert response.status_code == 302
    assert not [p for p in db.list_plans(active_only=False) if p["name"] == "Слишком много сроков"]

    four = dict(five)
    four["name"] = "Четыре срока"
    four["option_value"] = ["7", "14", "30", "90"]
    four["option_price"] = ["20", "35", "60", "150"]
    response = client.post("/admin/plans", data=four, follow_redirects=False)
    assert response.status_code == 302
    created = [p for p in db.list_plans(active_only=False) if p["name"] == "Четыре срока"]
    assert len(created) == 1
    assert len(created[0]["price_options"]) == 4


def test_card_shows_purchase_start_when_flag_disabled(app, client):
    host_id = db.create_host("Host", "https://panel.test", "token", "1")
    db.create_plan(
        host_id, "Базовый", 1, 20, device_limit=1, traffic_limit_gb=50,
        start_on_first_use=0, duration_value=7, duration_unit="day",
    )
    html = client.get("/tariffs").get_data(as_text=True)
    assert "Старт после покупки" in html
    assert "Старт после первого использования" not in html
    assert '<span class="plan-start-tip" role="tooltip">Старт после покупки</span>' in html
