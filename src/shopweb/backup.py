"""Самостоятельный бэкап: база магазина + ключ шифрования в одном ZIP."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import config, crypto, db

FORMAT = "3xui-shop-backup"
VERSION = 1
DB_NAME = "shop.db"
MANIFEST_NAME = "manifest.json"


def _database_snapshot(destination: Path) -> None:
    source = sqlite3.connect(config.DB_PATH, timeout=30)
    target = sqlite3.connect(destination)
    try:
        with target:
            source.backup(target)
    finally:
        source.close()
        target.close()


def create_archive(*, include_secret: bool = True) -> Path:
    """Создаёт ZIP с консистентной копией БД.

    По умолчанию кладём в манифест и SHOP_SECRET_KEY: архив самодостаточный,
    его можно восстановить на этой же или новой установке одним файлом.
    include_secret=False оставлен для непубличных/диагностических сценариев.
    """
    fd, db_temp_name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db_temp = Path(db_temp_name)
    fd, archive_name = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    archive = Path(archive_name)
    try:
        _database_snapshot(db_temp)
        manifest = {
            "format": FORMAT,
            "version": VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if include_secret:
            manifest["secret_key"] = config.SECRET_KEY
        else:
            manifest["secret_key_omitted"] = True
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_temp, DB_NAME)
            zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
        return archive
    except Exception:
        archive.unlink(missing_ok=True)
        raise
    finally:
        db_temp.unlink(missing_ok=True)


def _read_manifest(archive: zipfile.ZipFile) -> dict:
    try:
        raw = archive.read(MANIFEST_NAME)
    except KeyError as exc:
        raise ValueError("В архиве нет manifest.json") from exc
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Повреждён manifest.json") from exc
    if manifest.get("format") != FORMAT:
        raise ValueError("Неизвестный формат бэкапа")
    if int(manifest.get("version") or 0) > VERSION:
        raise ValueError("Бэкап создан более новой версией сайта")
    if not str(manifest.get("secret_key") or "").strip() and not manifest.get(
        "secret_key_omitted"
    ):
        raise ValueError("В бэкапе нет ключа шифрования")
    return manifest


def reencrypt_database(path: Path, source_secret: str, target_secret: str | None = None) -> int:
    """Перешифровывает секреты БД с ключа бэкапа на ключ текущей установки."""
    target_secret = target_secret or config.SECRET_KEY
    changed = 0
    conn = sqlite3.connect(path)
    try:
        with conn:
            setting_keys = db.SENSITIVE_SETTINGS
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            for key, value in rows:
                if key not in setting_keys or not value:
                    continue
                if not str(value).startswith(crypto.PREFIX):
                    continue
                if source_secret == target_secret:
                    continue
                plain = crypto.decrypt_with_key(str(value), source_secret)
                conn.execute(
                    "UPDATE settings SET value = ? WHERE key = ?",
                    (crypto.encrypt_with_key(plain, target_secret), key),
                )
                changed += 1
            if source_secret != target_secret:
                hosts = conn.execute(
                    "SELECT id, api_token FROM hosts WHERE api_token IS NOT NULL AND api_token != ''"
                ).fetchall()
                for host_id, token in hosts:
                    if not str(token).startswith(crypto.PREFIX):
                        continue
                    plain = crypto.decrypt_with_key(str(token), source_secret)
                    conn.execute(
                        "UPDATE hosts SET api_token = ? WHERE id = ?",
                        (crypto.encrypt_with_key(plain, target_secret), host_id),
                    )
                    changed += 1
    except Exception:
        conn.close()
        raise
    conn.close()
    return changed


def prepare_archive(archive_path: Path) -> Path:
    """Распаковывает ZIP и готовит БД к восстановлению в текущую установку."""
    temp_dir = Path(tempfile.mkdtemp(prefix="shop-restore-"))
    db_path = temp_dir / DB_NAME
    try:
        with zipfile.ZipFile(archive_path) as zf:
            names = set(zf.namelist())
            if DB_NAME not in names:
                raise ValueError("В архиве нет базы shop.db")
            manifest = _read_manifest(zf)
            with zf.open(DB_NAME) as source, db_path.open("wb") as target:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
        db.validate_database_file(db_path)
        source_secret = str(manifest.get("secret_key") or config.SECRET_KEY)
        reencrypt_database(db_path, source_secret)
        return db_path
    except Exception:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
