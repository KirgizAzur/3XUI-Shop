from __future__ import annotations

from datetime import datetime, timedelta, timezone

from shopweb import db, notifications, provisioning


def test_expiry_notification_is_sent_once(app, monkeypatch):
    user, _ = db.create_user(
        "expiry-notify@test.local",
        "hash",
        "Пользователь",
        telegram_id=123456789,
    )
    assert user is not None
    host_id = db.create_host("Expiry host", "https://panel.test", "token", "1")
    expiry = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat(timespec="seconds")
    key_id = db.create_key(
        int(user["id"]),
        host_id,
        "expiry-uuid",
        "expiry-token",
        "expiry-notify@test.local",
        expiry,
    )
    sent: list[dict] = []
    monkeypatch.setattr(
        notifications,
        "notify_key_expiry",
        lambda key: sent.append(key) or True,
    )

    first = provisioning.notify_expiring_keys()
    assert first == {"sent": 1, "failed": 0}
    assert sent[0]["id"] == key_id

    second = provisioning.notify_expiring_keys()
    assert second == {"sent": 0, "failed": 0}
    assert len(sent) == 1


def test_expiry_notification_respects_user_setting(app, monkeypatch):
    user, _ = db.create_user(
        "no-expiry-notify@test.local",
        "hash",
        "Пользователь",
        telegram_id=987654321,
    )
    assert user is not None
    db.update_user(int(user["id"]), notify_expiry=0)
    host_id = db.create_host("No notify host", "https://panel.test", "token", "1")
    expiry = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat(timespec="seconds")
    db.create_key(
        int(user["id"]),
        host_id,
        "no-expiry-uuid",
        "no-expiry-token",
        "no-expiry-notify@test.local",
        expiry,
    )
    called: list[dict] = []
    monkeypatch.setattr(notifications, "notify_key_expiry", lambda key: called.append(key) or True)

    assert provisioning.notify_expiring_keys() == {"sent": 0, "failed": 0}
    assert called == []
