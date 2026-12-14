from __future__ import annotations

from shopweb import db, notifications


def test_admin_problem_alerts_are_deduplicated(app, monkeypatch):
    db.set_settings(
        {
            "telegram_notifications_enabled": "1",
            "telegram_bot_token": "test-token",
            "telegram_admin_user_id": "",
        }
    )
    admin, _ = db.create_user("alert-admin@test.local", "hash", "Admin")
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1, telegram_id=12345)
    sent: list[str] = []
    monkeypatch.setattr(notifications, "notify_async", lambda text: sent.append(text))

    assert notifications.notify_admin_problem(
        "test_problem",
        "Тестовая проблема",
        "Подробности",
        dedupe_key="test_problem:1",
        cooldown_seconds=3600,
    ) is True
    assert notifications.notify_admin_problem(
        "test_problem",
        "Тестовая проблема",
        "Подробности",
        dedupe_key="test_problem:1",
        cooldown_seconds=3600,
    ) is False
    assert len(sent) == 1
    assert "Тестовая проблема" in sent[0]
