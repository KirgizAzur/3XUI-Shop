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


def test_subscription_stats_lists_ips_and_can_reset(app, client, monkeypatch):
    from shopweb import xui

    user, key_id, _ = _make_key(client, balance=500)
    monkeypatch.setattr(
        xui,
        "client_ips",
        lambda host, email: [
            {"ip": "203.0.113.7", "last_seen": "2026-12-13T01:00:00+00:00"},
            {"ip": "198.51.100.4", "last_seen": ""},
        ],
    )
    monkeypatch.setattr(xui, "traffic_used", lambda host, email: 2 * 1024 ** 3)
    monkeypatch.setattr(xui, "clear_client_ips", lambda host, email: True)
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Статистика" in page
    assert "203.0.113.7" in page
    assert "Сбросить IP" in page
    response = client.post(
        f"/account/subscriptions/{key_id}/clear-ips",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Журнал IP-адресов сброшен" in response.get_data(as_text=True)
