from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from conftest import register

from shopweb import backup, config, crypto, db


def test_backup_archive_contains_database_and_secret():
    archive = backup.create_archive()
    try:
        with zipfile.ZipFile(archive) as zf:
            assert "shop.db" in zf.namelist()
            assert "manifest.json" in zf.namelist()
            manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format"] == backup.FORMAT
        assert manifest["secret_key"] == config.SECRET_KEY
    finally:
        archive.unlink(missing_ok=True)


def test_backup_archive_restores_via_admin(app, client, tmp_path: Path):
    register(client, "backupadmin@test.local")
    db.set_setting("brand_name", "До бэкапа")
    archive = backup.create_archive()
    try:
        db.set_setting("brand_name", "После бэкапа")
        with archive.open("rb") as handle:
            response = client.post(
                "/admin/restore",
                data={"database": (handle, "shop-backup.zip")},
                content_type="multipart/form-data",
                follow_redirects=True,
            )
        assert response.status_code == 200
        assert db.get_setting("brand_name") == "До бэкапа"
    finally:
        archive.unlink(missing_ok=True)


def test_reencrypt_database_from_backup_secret(tmp_path: Path):
    source_secret = "source-secret-0123456789"
    target_secret = "target-secret-0123456789"
    path = tmp_path / "backup.db"
    source = sqlite3.connect(path)
    source.executescript(
        """
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE hosts (id INTEGER PRIMARY KEY, api_token TEXT);
        """
    )
    source.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)",
        ("telegram_bot_token", crypto.encrypt_with_key("bot-token", source_secret)),
    )
    source.execute(
        "INSERT INTO hosts (id, api_token) VALUES (?, ?)",
        (1, crypto.encrypt_with_key("panel-token", source_secret)),
    )
    source.commit()
    source.close()

    changed = backup.reencrypt_database(path, source_secret, target_secret)
    assert changed == 2
    conn = sqlite3.connect(path)
    token = conn.execute(
        "SELECT value FROM settings WHERE key = 'telegram_bot_token'"
    ).fetchone()[0]
    api_token = conn.execute("SELECT api_token FROM hosts WHERE id = 1").fetchone()[0]
    conn.close()
    assert crypto.decrypt_with_key(token, target_secret) == "bot-token"
    assert crypto.decrypt_with_key(api_token, target_secret) == "panel-token"
