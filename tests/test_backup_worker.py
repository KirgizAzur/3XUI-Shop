from __future__ import annotations

from shopweb import backup_worker, db


def test_backup_worker_sends_due_archive(app, monkeypatch, tmp_path):
    archive = tmp_path / "shop-backup.zip"
    archive.write_bytes(b"backup")
    db.set_settings(
        {
            "backup_telegram_enabled": "1",
            "backup_interval_value": "1",
            "backup_interval_unit": "day",
            "backup_last_sent_at": "",
            "telegram_notifications_enabled": "1",
            "telegram_bot_token": "test-token",
        }
    )
    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        backup_worker.backup,
        "create_archive",
        lambda **kwargs: archive,
    )
    monkeypatch.setattr(
        backup_worker.notifications,
        "send_admin_document",
        lambda path, filename, caption: sent.append((path, filename, caption)) or 1,
    )

    result = backup_worker.run_due()
    assert result == {"sent": 1, "reason": "ok"}
    assert sent and sent[0][0] == str(archive)
    assert not archive.exists()
    assert db.get_setting("backup_last_sent_at")

    assert backup_worker.run_due() == {"sent": 0, "reason": "not_due"}
