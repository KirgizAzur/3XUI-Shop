from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from conftest import register

from shopweb import db, pricing, provisioning


def _plan_with_durations(*, traffic_limit_gb: int = 500, start_on_first_use: int = 0):
    host_id = db.create_host("Scale Host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id,
        "Pro",
        1,
        100,
        traffic_limit_gb=traffic_limit_gb,
        start_on_first_use=start_on_first_use,
        traffic_renewal_mode="reset",
        duration_options=[
            {"value": 30, "unit": "day", "price": 100},
            {"value": 90, "unit": "day", "price": 270},
            {"value": 365, "unit": "day", "price": 840},
        ],
    )
    return host_id, plan_id


def test_effective_traffic_limit_scales_with_duration():
    pro = {"duration_value": 30, "duration_unit": "day", "traffic_limit_gb": 500}
    assert pricing.effective_traffic_limit_gb(pro, 30, "day") == 500
    assert pricing.effective_traffic_limit_gb(pro, 90, "day") == 1500
    assert pricing.effective_traffic_limit_gb(pro, 180, "day") == 3000
    assert pricing.effective_traffic_limit_gb(pro, 365, "day") == 6000
    assert pricing.effective_traffic_limit_gb(pro, 1, "year") == 6000

    plus = {"duration_value": 30, "duration_unit": "day", "traffic_limit_gb": 250}
    assert pricing.effective_traffic_limit_gb(plus, 365, "day") == 3000

    basic = {"duration_value": 7, "duration_unit": "day", "traffic_limit_gb": 50}
    assert pricing.effective_traffic_limit_gb(basic, 7, "day") == 50
    assert pricing.effective_traffic_limit_gb(basic, 14, "day") == 100

    unlimited = {"duration_value": 30, "duration_unit": "day", "traffic_limit_gb": 0}
    assert pricing.effective_traffic_limit_gb(unlimited, 365, "day") == 0


def test_plan_price_options_include_traffic_for_each_duration():
    plan = {
        "duration_value": 30,
        "duration_unit": "day",
        "traffic_limit_gb": 500,
        "duration_options": [
            {"value": 30, "unit": "day", "price": 100},
            {"value": 90, "unit": "day", "price": 270},
            {"value": 365, "unit": "day", "price": 840},
        ],
    }
    options = pricing.plan_price_options(plan)
    assert [option["traffic_limit_gb"] for option in options] == [500, 1500, 6000]
    assert [option["traffic_label"] for option in options] == [
        "500 ГБ",
        "1500 ГБ",
        "6000 ГБ",
    ]


def test_traffic_mode_metadata_for_periodic_and_fixed():
    base = {
        "duration_value": 30,
        "duration_unit": "day",
        "traffic_limit_gb": 500,
        "duration_options": [
            {"value": 30, "unit": "day", "price": 100},
            {"value": 90, "unit": "day", "price": 270},
            {"value": 365, "unit": "day", "price": 840},
        ],
    }
    periodic = pricing.plan_price_options({**base, "traffic_mode": "periodic"})
    assert [option["traffic_limit_gb"] for option in periodic] == [500, 500, 500]
    assert [option["traffic_label"] for option in periodic] == [
        "500 ГБ / 30 дн",
        "500 ГБ / 30 дн",
        "500 ГБ / 30 дн",
    ]
    assert all(option["traffic_period_days"] == 30 for option in periodic)

    fixed = pricing.plan_price_options({**base, "traffic_mode": "fixed"})
    assert [option["traffic_limit_gb"] for option in fixed] == [500, 500, 500]
    assert [option["traffic_label"] for option in fixed] == ["500 ГБ"] * 3
    assert all(option["traffic_period_days"] == 0 for option in fixed)


def test_tariffs_and_checkout_show_traffic_for_selected_duration(app, client):
    _, plan_id = _plan_with_durations()
    html = client.get("/tariffs").get_data(as_text=True)
    assert 'data-traffic-label="500 ГБ"' in html
    assert 'data-traffic-label="1500 ГБ"' in html
    assert 'data-traffic-label="6000 ГБ"' in html
    assert "data-plan-traffic" in html

    register(client, "traffic-ui@test.local")
    checkout = client.get(f"/account/checkout/{plan_id}?option=2").get_data(as_text=True)
    assert "365 дней" in checkout
    assert "<strong>6000 ГБ</strong>" in checkout
    assert "6000 ГБ трафика на весь срок" in checkout


def test_admin_can_choose_traffic_mode(app, client):
    host_id = db.create_host("Admin Mode Host", "https://panel.test", "token", "1")
    register(client, "mode-admin@test.local")
    response = client.post(
        "/admin/plans",
        data={
            "host_id": str(host_id),
            "name": "Plus",
            "option_value": ["30", "90", "365"],
            "option_unit": ["day", "day", "day"],
            "option_price": ["50", "135", "420"],
            "option_old_price": ["", "", ""],
            "device_limit": "2",
            "device_limit_type": "hwid",
            "traffic_limit_gb": "250",
            "traffic_mode": "periodic",
            "traffic_renewal_mode": "carry",
            "is_active": "on",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    plan = next(p for p in db.list_plans(active_only=False) if p["name"] == "Plus")
    assert plan["traffic_mode"] == "periodic"
    assert plan["traffic_limit_gb"] == 250
    assert plan["traffic_renewal_mode"] == "carry"
    assert [option["traffic_label"] for option in plan["price_options"]] == [
        "250 ГБ / 30 дн",
        "250 ГБ / 30 дн",
        "250 ГБ / 30 дн",
    ]

    page = client.get("/admin/plans").get_data(as_text=True)
    assert 'name="traffic_mode"' in page
    assert "Раз в период" in page
    assert "На весь срок" in page
    assert "Фикс. лимит" in page
    assert "<span>При продлении подписки</span>" not in page
    assert 'name="traffic_renewal_mode"' in page
    assert "Продление: сброс" in page
    assert "Продление: перенос" in page
    assert 'class="traffic-mode-fields"' in page
    assert 'class="plan-form-limits field-wide"' in page
    assert '<option value="carry" selected>' in page
    assert "Базовый срок — первый вариант срока" not in page

    response = client.post(
        f"/admin/plans/{plan['id']}",
        data={
            "host_id": str(host_id),
            "name": "Plus",
            "option_value": ["30", "90", "365"],
            "option_unit": ["day", "day", "day"],
            "option_price": ["50", "135", "420"],
            "option_old_price": ["", "", ""],
            "device_limit": "2",
            "device_limit_type": "hwid",
            "traffic_limit_gb": "250",
            "traffic_mode": "fixed",
            "traffic_renewal_mode": "carry",
            "is_active": "on",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    updated = db.get_plan(plan["id"])
    assert updated["traffic_mode"] == "fixed"
    assert [option["traffic_label"] for option in updated["price_options"]] == [
        "250 ГБ",
        "250 ГБ",
        "250 ГБ",
    ]

    response = client.post(
        f"/admin/plans/{plan['id']}",
        data={
            "host_id": str(host_id),
            "name": "Plus",
            "option_value": ["30", "90", "365"],
            "option_unit": ["day", "day", "day"],
            "option_price": ["50", "135", "420"],
            "option_old_price": ["", "", ""],
            "device_limit": "2",
            "device_limit_type": "hwid",
            "traffic_limit_gb": "250",
            "traffic_mode": "fixed",
            "is_active": "on",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert db.get_plan(plan["id"])["traffic_renewal_mode"] == "carry"


def test_admin_form_defaults_to_hwid_periodic_reset(app, client):
    host_id = db.create_host("Defaults Host", "https://panel.test", "token", "1")
    register(client, "defaults-admin@test.local")
    page = client.get("/admin/plans").get_data(as_text=True)
    assert '<option value="hwid" selected>Limit HWID</option>' in page
    assert page.index('<option value="hwid"') < page.index('<option value="ip"')
    assert '<option value="periodic" selected>Раз в период</option>' in page
    assert '<option value="reset" selected>Продление: сброс</option>' in page

    response = client.post(
        "/admin/plans",
        data={
            "host_id": str(host_id),
            "name": "Defaults",
            "option_value": ["30"],
            "option_unit": ["day"],
            "option_price": ["100"],
            "option_old_price": [""],
            "device_limit": "3",
            "traffic_limit_gb": "500",
            "is_active": "on",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    plan = next(p for p in db.list_plans(active_only=False) if p["name"] == "Defaults")
    assert plan["device_limit_type"] == "hwid"
    assert plan["traffic_mode"] == "periodic"
    assert plan["traffic_renewal_mode"] == "reset"


def test_periodic_and_fixed_traffic_render_in_tariffs_and_checkout(app, client):
    register(client, "traffic-modes-ui@test.local")
    host_id = db.create_host("Modes Host", "https://panel.test", "token", "1")
    for mode, name in (("periodic", "Periodic"), ("fixed", "Fixed")):
        plan_id = db.create_plan(
            host_id,
            name,
            30,
            250,
            duration_value=30,
            duration_unit="day",
            traffic_limit_gb=250,
            traffic_mode=mode,
            duration_options=[
                {"value": 30, "unit": "day", "price": 250},
                {"value": 90, "unit": "day", "price": 650},
            ],
        )
        if mode == "periodic":
            page = client.get("/tariffs").get_data(as_text=True)
            assert 'data-traffic-label="250 ГБ / 30 дн"' in page
            checkout = client.get(f"/account/checkout/{plan_id}?option=1").get_data(as_text=True)
            assert "250 ГБ / 30 дн" in checkout
            assert "250 ГБ трафика каждые 30 дн" in checkout
        else:
            checkout = client.get(f"/account/checkout/{plan_id}?option=1").get_data(as_text=True)
            assert "<strong>250 ГБ</strong>" in checkout
            assert "250 ГБ трафика на весь срок (без сброса)" in checkout


def test_purchase_365_days_gets_scaled_traffic(app, client, monkeypatch):
    _, plan_id = _plan_with_durations()
    register(client, "traffic-year@test.local")
    user = db.get_user_by_email("traffic-year@test.local")
    db.adjust_balance(int(user["id"]), 2000)
    calls: list[dict] = []
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {"uuid": "u", "sub_token": "t"},
    )

    with client.session_transaction() as sess:
        sess["checkout_token"] = "token-year"
    response = client.post(
        f"/account/checkout/{plan_id}",
        data={
            "checkout_token": "token-year",
            "option_index": "2",
            "payment_method": "balance",
            "email": "traffic-year@test.local",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    provisioning.wait_for_fulfillment_idle()
    public_id = response.headers["Location"].rsplit("/", 1)[-1]
    order = db.get_order_by_public_id(public_id)
    assert order["status"] == "completed"
    assert order["duration_value"] == 365
    key = db.get_key(int(order["key_id"]))
    assert key["traffic_limit_gb"] == 6000
    assert calls[-1]["traffic_limit_gb"] == 6000


@pytest.mark.parametrize(
    ("mode", "expected_limit", "expected_period_days"),
    [("periodic", 500, 30), ("fixed", 500, 0), ("total", 1500, 0)],
)
def test_purchase_applies_selected_traffic_mode(
    app, monkeypatch, mode, expected_limit, expected_period_days
):
    user, _ = db.create_user(f"mode-{mode}@test.local", "hash", "Пользователь")
    host_id = db.create_host("Mode Host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id,
        f"Pro {mode}",
        30,
        100,
        duration_value=30,
        duration_unit="day",
        traffic_limit_gb=500,
        traffic_mode=mode,
        duration_options=[
            {"value": 30, "unit": "day", "price": 100},
            {"value": 90, "unit": "day", "price": 270},
        ],
    )
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=270,
        discount=0,
        total=270,
        plan_id=plan_id,
        host_id=host_id,
        months=3,
        duration_value=90,
        duration_unit="day",
        payment_method="balance",
        status="paid",
    )
    calls: list[dict] = []
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {"uuid": "u", "sub_token": "t"},
    )
    result = provisioning.provision_purchase(order)
    assert result["ok"] is True
    key = db.get_key(int(result["key_id"]))
    assert key["traffic_mode"] == mode
    assert key["traffic_quota_gb"] == 500
    assert key["traffic_limit_gb"] == expected_limit
    assert key["traffic_period_days"] == expected_period_days
    assert calls[-1]["traffic_limit_gb"] == expected_limit
    if mode == "periodic":
        assert key["traffic_period_started_at"]
    else:
        assert key["traffic_period_started_at"] is None


def test_periodic_traffic_resets_each_base_period(app, monkeypatch):
    user, _ = db.create_user("periodic-reset@test.local", "hash", "Пользователь")
    host_id = db.create_host("Reset Host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id,
        "Periodic",
        30,
        100,
        duration_value=30,
        duration_unit="day",
        traffic_limit_gb=500,
        traffic_mode="periodic",
        duration_options=[{"value": 30, "unit": "day", "price": 100}],
    )
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expiry = (now + timedelta(days=60)).isoformat(timespec="seconds")
    started_due = (now - timedelta(days=31)).isoformat(timespec="seconds")
    started_fresh = (now - timedelta(days=10)).isoformat(timespec="seconds")
    due_id = db.create_key(
        int(user["id"]), host_id, "uuid-due", "token-due", "due@test.local", expiry,
        device_limit=3, traffic_limit_gb=500, plan_id=plan_id,
        traffic_mode="periodic", traffic_quota_gb=500, traffic_period_days=30,
        traffic_period_started_at=started_due,
    )
    fresh_id = db.create_key(
        int(user["id"]), host_id, "uuid-fresh", "token-fresh", "fresh@test.local", expiry,
        device_limit=3, traffic_limit_gb=500, plan_id=plan_id,
        traffic_mode="periodic", traffic_quota_gb=500, traffic_period_days=30,
        traffic_period_started_at=started_fresh,
    )
    other_id = db.create_key(
        int(user["id"]), host_id, "uuid-other", "token-other", "other@test.local", expiry,
        device_limit=3, traffic_limit_gb=500, plan_id=plan_id,
        traffic_mode="fixed", traffic_quota_gb=500, traffic_period_days=0,
    )
    calls: list[dict] = []
    resets: list[str] = []
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {"uuid": "u", "sub_token": "t"},
    )
    monkeypatch.setattr(
        provisioning.xui,
        "reset_client_traffic",
        lambda host, email: resets.append(email) or True,
    )
    result = provisioning.reset_periodic_traffic(now=now)
    assert result == {"reset": 1, "failed": 0}
    assert resets == ["due@test.local"]
    assert calls[0]["traffic_limit_gb"] == 500
    due = db.get_key(due_id)
    assert due["traffic_limit_gb"] == 500
    assert due["traffic_period_started_at"] == (
        now - timedelta(days=1)
    ).isoformat(timespec="seconds")
    assert db.get_key(fresh_id)["traffic_period_started_at"] == started_fresh
    assert db.get_key(other_id)["traffic_limit_gb"] == 500
    assert provisioning.reset_periodic_traffic(now=now) == {"reset": 0, "failed": 0}
    assert provisioning.next_traffic_reset_at(due, now=now) == now + timedelta(days=29)


def test_pending_periodic_key_starts_period_on_activation(app, monkeypatch):
    user, _ = db.create_user("pending-periodic@test.local", "hash", "Пользователь")
    host_id, plan_id = _plan_with_durations(start_on_first_use=1)
    db.update_plan(plan_id, traffic_mode="periodic")
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=270,
        discount=0,
        total=270,
        plan_id=plan_id,
        host_id=host_id,
        months=3,
        duration_value=90,
        duration_unit="day",
        payment_method="balance",
        status="paid",
    )
    calls: list[dict] = []
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {"uuid": "u", "sub_token": "t"},
    )
    result = provisioning.provision_purchase(order)
    assert result["ok"] is True
    key = db.get_key(int(result["key_id"]))
    assert key["traffic_mode"] == "periodic"
    assert key["traffic_limit_gb"] == 500
    assert key["traffic_period_days"] == 30
    assert key["traffic_period_started_at"] is None
    monkeypatch.setattr(provisioning.xui, "traffic_used", lambda host, email: 1024)
    assert provisioning.activate_pending_key(key) is True
    activated = db.get_key(int(key["id"]))
    assert activated["traffic_period_started_at"]
    assert activated["traffic_limit_gb"] == 500
    assert calls[-1]["traffic_limit_gb"] == 500


@pytest.mark.parametrize(
    ("mode", "expected_quota", "expect_reset"),
    [("reset", 1500, True), ("carry", 2000, False)],
)
def test_renewal_scales_new_quota_by_selected_duration(
    app, monkeypatch, mode, expected_quota, expect_reset
):
    user, _ = db.create_user(f"scale-{mode}@test.local", "hash", "Пользователь")
    host_id = db.create_host("Renew Host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id,
        f"Pro {mode}",
        30,
        100,
        duration_value=30,
        duration_unit="day",
        traffic_limit_gb=500,
        traffic_renewal_mode=mode,
        duration_options=[
            {"value": 30, "unit": "day", "price": 100},
            {"value": 90, "unit": "day", "price": 270},
        ],
    )
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    key_id = db.create_key(
        int(user["id"]),
        host_id,
        f"uuid-{mode}",
        f"token-{mode}",
        f"scale-{mode}@test.local",
        expiry,
        device_limit=1,
        traffic_limit_gb=500,
        plan_id=plan_id,
    )
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=270,
        discount=0,
        total=270,
        plan_id=plan_id,
        host_id=host_id,
        key_id=key_id,
        months=3,
        duration_value=90,
        duration_unit="day",
        payment_method="balance",
        status="paid",
    )
    calls: list[dict] = []
    resets: list[tuple] = []
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {"uuid": "u", "sub_token": "t"},
    )
    monkeypatch.setattr(
        provisioning.xui,
        "reset_client_traffic",
        lambda host, email: resets.append((host, email)) or True,
    )
    result = provisioning.provision_purchase(order)
    assert result["ok"] is True
    assert calls[0]["traffic_limit_gb"] == expected_quota
    assert bool(resets) is expect_reset
    assert db.get_key(key_id)["traffic_limit_gb"] == expected_quota


def test_pending_activation_keeps_scaled_traffic(app, monkeypatch):
    user, _ = db.create_user("scale-pending@test.local", "hash", "Пользователь")
    host_id, plan_id = _plan_with_durations(start_on_first_use=1)
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=840,
        discount=0,
        total=840,
        plan_id=plan_id,
        host_id=host_id,
        months=12,
        duration_value=365,
        duration_unit="day",
        payment_method="balance",
        status="paid",
    )
    calls: list[dict] = []
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {"uuid": "u", "sub_token": "t"},
    )
    result = provisioning.provision_purchase(order)
    assert result["ok"] is True
    key = db.get_key(int(result["key_id"]))
    assert key["pending_activation"] == 1
    assert key["traffic_limit_gb"] == 6000
    assert calls[0]["traffic_limit_gb"] == 6000

    monkeypatch.setattr(provisioning.xui, "traffic_used", lambda host, email: 1024)
    assert provisioning.activate_pending_key(key) is True
    assert calls[-1]["traffic_limit_gb"] == 6000
    activated = db.get_key(int(key["id"]))
    assert activated["pending_activation"] == 0
    expiry = datetime.fromisoformat(activated["expiry_at"])
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    days = (expiry - datetime.now(timezone.utc)).total_seconds() / 86400
    assert 363.5 < days < 365.5
