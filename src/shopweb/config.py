"""Конфигурация приложения 3XUI Shop.

Все значения читаются из переменных окружения (или .env рядом с проектом).
По умолчанию приложение работает из каталога проекта, поэтому одинаково
запускается и через systemd, и в Docker, и локально на Windows.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "да"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _default_project_root() -> Path:
    # src/shopweb/config.py -> корень проекта (editable-установка).
    package_root = Path(__file__).resolve().parents[2]
    # При установке wheel пакет лежит в site-packages, поэтому сначала
    # проверяем текущий каталог: обычно приложение запускают из корня проекта.
    for candidate in (Path.cwd(), package_root):
        try:
            if (candidate / "pyproject.toml").is_file() or (candidate / "src" / "shopweb").is_dir():
                return candidate
        except OSError:
            continue
    return package_root


_PROJECT_ROOT_GUESS = _default_project_root()
try:
    from dotenv import load_dotenv

    # .env рядом с проектом имеет приоритет, затем — текущий каталог.
    load_dotenv(_PROJECT_ROOT_GUESS / ".env", override=False)
    load_dotenv(Path.cwd() / ".env", override=False)
except Exception:  # pragma: no cover - dotenv необязателен
    pass

PROJECT_ROOT = Path(os.getenv("SHOP_ROOT") or _PROJECT_ROOT_GUESS).expanduser()

DATA_DIR = Path(
    os.getenv("SHOP_DATA_DIR") or (PROJECT_ROOT / "data")
).expanduser()
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("SHOP_DB_PATH") or (DATA_DIR / "shop.db")).expanduser()
BACKUP_DIR = Path(os.getenv("SHOP_BACKUP_DIR") or (DATA_DIR / "backups")).expanduser()
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR = Path(os.getenv("SHOP_UPLOAD_DIR") or (DATA_DIR / "uploads")).expanduser()
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

BIND_HOST = (os.getenv("SHOP_BIND_HOST") or "127.0.0.1").strip() or "127.0.0.1"
PORT = _env_int("SHOP_PORT", 1488)

# Публичный адрес сайта (https://vpn.example.com). Нужен для платёжных
# callback/return URL, если приложение стоит за reverse-proxy.
PUBLIC_URL = (os.getenv("SHOP_PUBLIC_URL") or "").strip().rstrip("/")

# Подпуть публикации сайта (например /shop). Nginx при этом срезает префикс
# и передаёт X-Forwarded-Prefix — Flask формирует ссылки с учётом подпути.
BASE_PATH = (os.getenv("SHOP_BASE_PATH") or "").strip()
if BASE_PATH and not BASE_PATH.startswith("/"):
    BASE_PATH = "/" + BASE_PATH
BASE_PATH = BASE_PATH.rstrip("/")

BEHIND_PROXY = _env_bool("SHOP_BEHIND_PROXY", True)
CLEANUP_ENABLED = _env_bool("SHOP_CLEANUP_ENABLED", True)
SECURE_COOKIES = _env_bool("SHOP_SECURE_COOKIES", PUBLIC_URL.startswith("https://"))

SESSION_DAYS = _env_int("SHOP_SESSION_DAYS", 30)
SESSION_COOKIE = "xshop_session"

# Доверять X-Forwarded-* только когда приложение действительно за прокси.
# (ProxyFix настраивается в app.py при SHOP_BEHIND_PROXY=true.)


def _load_secret_key() -> str:
    raw = (
        os.getenv("SHOP_SECRET_KEY")
        or os.getenv("SECRET_KEY")
        or ""
    ).strip()
    if raw and not raw.lower().startswith(("change-me", "changeme")):
        return raw
    key_file = Path(os.getenv("SHOP_SECRET_FILE") or (PROJECT_ROOT / ".shop_secret"))
    try:
        if key_file.exists():
            existing = key_file.read_text(encoding="utf-8").strip()
            if existing:
                return existing
        generated = secrets.token_urlsafe(48)
        key_file.write_text(generated, encoding="utf-8")
        try:
            key_file.chmod(0o600)
        except OSError:
            pass
        return generated
    except OSError:
        # Последний шанс: непостоянный ключ (сессии и шифрование сбросятся
        # после перезапуска). Лучше, чем падать на старте.
        return secrets.token_urlsafe(48)


SECRET_KEY = _load_secret_key()

# Настройки безопасности cookie.
SESSION_COOKIE_SECURE = SECURE_COOKIES
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# Ограничения на размер загружаемых данных (у нас нет файлов, но пусть будет).
MAX_CONTENT_LENGTH = 64 * 1024 * 1024

LOG_LEVEL = (os.getenv("SHOP_LOG_LEVEL") or "INFO").upper()

# Автообновление панели: общий каталог с хостовым обработчиком обновлений.
UPDATER_DIR = Path(os.getenv("SHOP_UPDATER_DIR") or "/run/shop-updater").expanduser()
BUILD_COMMIT = (os.getenv("SHOP_BUILD_COMMIT") or "").strip()
UPDATE_REPO = (os.getenv("SHOP_UPDATE_REPO") or "KirgizAzur/3XUI-Shop").strip()
UPDATE_BRANCH = (os.getenv("SHOP_UPDATE_BRANCH") or "main").strip()
