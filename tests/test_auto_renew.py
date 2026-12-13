from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db, provisioning


def _make_key(client, *, expires_in_hours: int = 12, balance: float = 500) -> tuple[dict, int, int]:
    register(client, "autorenew@test.local")
    user = db.get_user_by_email("autorenew@test.local")
    assert user is not None
    host_id = db.create_host(
        "Auto Host",
        "https://127.0.0.1:2053",
        "auto-token",
        "1",
        subscription_base="https://sub.test/sub/{token}",
    )
    plan_id = db.create_plan(host_id, "Auto month", 1, 299.0, None, "")
    expiry = (datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)).isoformat(
        timespec="seconds"
    )
    key_id = db.create_key(
        user_id=int(user["id"]),
        host_id=host_id,
        client_uuid="auto-uuid",
        sub_token="auto-token",
        email="autorenew@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )
    db.set_balance(int(user["id"]), balance)
    db.set_auto_renew(key_id, True)
    return user, key_id, plan_id


def test_auto_renew_charges_balance_and_extends(app, client, monkeypatch):
    monkeypatch.setattr(
        "shopweb.xui.upsert_client",
        lambda *args, **kwargs: {"uuid": "auto-uuid", "sub_token": "auto-token"},
    )
    user, key_id, _ = _make_key(client, balance=500)
    before = db.get_key(key_id)
    result = provisioning.auto_renew_keys()
    assert result["renewed"] == 1
    after = db.get_key(key_id)
    assert after["auto_renew"] == 1
    assert after["expiry_at"] > before["expiry_at"]
    assert db.get_user(int(user["id"]))["balance"] == 201.0
    transactions = db.user_transactions(int(user["id"]))
    assert transactions[0]["kind"] == "purchase"
    assert transactions[0]["amount"] == 299.0


def test_auto_renew_skips_insufficient_balance(app, client, monkeypatch):
    monkeypatch.setattr(
        "shopweb.xui.upsert_client",
        lambda *args, **kwargs: {"uuid": "auto-uuid", "sub_token": "auto-token"},
    )
    user, key_id, _ = _make_key(client, balance=10)
    before = db.get_key(key_id)
    result = provisioning.auto_renew_keys()
    assert result["skipped"] == 1
    assert db.get_key(key_id)["expiry_at"] == before["expiry_at"]
    assert db.get_user(int(user["id"]))["balance"] == 10


def test_auto_renew_ignores_keys_outside_window(app, client, monkeypatch):
    monkeypatch.setattr(
        "shopweb.xui.upsert_client",
        lambda *args, **kwargs: {"uuid": "auto-uuid", "sub_token": "auto-token"},
    )
    _, key_id, _ = _make_key(client, expires_in_hours=72, balance=500)
    before = db.get_key(key_id)
    result = provisioning.auto_renew_keys()
    assert result["renewed"] == 0
    assert db.get_key(key_id)["expiry_at"] == before["expiry_at"]


def test_subscription_auto_renew_toggle(app, client):
    user, key_id, _ = _make_key(client, balance=500)
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Автопродление" in page
    client.post(
        f"/account/subscriptions/{key_id}/auto-renew",
        data={"auto_renew": "0"},
        follow_redirects=True,
    )
    assert db.get_key(key_id)["auto_renew"] == 0
    client.post(
        f"/account/subscriptions/{key_id}/auto-renew",
        data={"auto_renew": "1"},
        follow_redirects=True,
    )
    assert db.get_key(key_id)["auto_renew"] == 1
