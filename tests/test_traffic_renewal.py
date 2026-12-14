from __future__ import annotations

from datetime import datetime, timedelta, timezone

from shopweb import db, provisioning


def _renewal_fixture(mode: str):
    user, _ = db.create_user(f"renew-{mode}@test.local", "hash", "Пользователь")
    assert user is not None
    host_id = db.create_host(f"Renew {mode}", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id,
        f"План {mode}",
        1,
        100,
        traffic_limit_gb=50,
        traffic_renewal_mode=mode,
    )
    expiry = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(timespec="seconds")
    key_id = db.create_key(
        int(user["id"]),
        host_id,
        f"uuid-{mode}",
        f"token-{mode}",
        f"renew-{mode}@test.local",
        expiry,
        device_limit=1,
        traffic_limit_gb=50,
        plan_id=plan_id,
    )
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=100,
        discount=0,
        total=100,
        plan_id=plan_id,
        host_id=host_id,
        key_id=key_id,
        months=1,
        duration_value=1,
        duration_unit="month",
        payment_method="balance",
        status="paid",
    )
    return key_id, order


def test_renewal_resets_traffic_by_default(app, monkeypatch):
    key_id, order = _renewal_fixture("reset")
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
    assert calls[0]["traffic_limit_gb"] == 50
    assert resets
    assert db.get_key(key_id)["traffic_limit_gb"] == 50


def test_renewal_carries_remaining_traffic_quota(app, monkeypatch):
    key_id, order = _renewal_fixture("carry")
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
    assert calls[0]["traffic_limit_gb"] == 100
    assert not resets
    assert db.get_key(key_id)["traffic_limit_gb"] == 100
