from __future__ import annotations

import io
import json
import shutil
import zipfile
from pathlib import Path

from shopweb import backup, backup_worker, config, db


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
    archive_kwargs: list[dict] = []

    def fake_create_archive(**kwargs):
        archive_kwargs.append(kwargs)
        return archive

    monkeypatch.setattr(
        backup_worker.backup,
        "create_archive",
        fake_create_archive,
    )
    monkeypatch.setattr(
        backup_worker.notifications,
        "send_admin_document",
        lambda path, filename, caption: sent.append((path, filename, caption)) or 1,
    )

    result = backup_worker.run_due()
    assert result == {"sent": 1, "reason": "ok"}
    assert sent and sent[0][0] == str(archive)
    assert archive_kwargs == [{"include_secret": True}]
    caption = sent[0][2]
    assert caption.startswith("🗄 <b>Автоматический бэкап магазина</b>\n")
    assert caption.count("\n") == 1
    for removed in (
        "Архив самодостаточный",
        "SHOP_SECRET_KEY",
        "Храните архив как пароль",
        "без ключа",
    ):
        assert removed not in caption
    assert not archive.exists()
    assert db.get_setting("backup_last_sent_at")

    assert backup_worker.run_due() == {"sent": 0, "reason": "not_due"}


def test_backup_worker_archive_is_self_contained(app, monkeypatch, tmp_path: Path):
    db.create_user(
        "auto-backup-owner@test.local",
        "hash",
        "Владелец",
        username="autobackupowner",
    )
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
    captured: dict[str, object] = {}

    def fake_send(path, filename, caption):
        captured["filename"] = filename
        captured["caption"] = caption
        captured["bytes"] = Path(path).read_bytes()
        return 1

    monkeypatch.setattr(
        backup_worker.notifications, "send_admin_document", fake_send
    )
    result = backup_worker.run_due()
    assert result == {"sent": 1, "reason": "ok"}
    with zipfile.ZipFile(io.BytesIO(captured["bytes"])) as zf:
        assert "shop.db" in zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["secret_key"] == config.SECRET_KEY
    assert not manifest.get("secret_key_omitted")

    # Такой ZIP восстанавливается как один самодостаточный файл.
    archive_path = tmp_path / "auto-backup.zip"
    archive_path.write_bytes(captured["bytes"])
    prepared = backup.prepare_archive(archive_path)
    try:
        assert prepared.exists()
    finally:
        shutil.rmtree(prepared.parent, ignore_errors=True)
