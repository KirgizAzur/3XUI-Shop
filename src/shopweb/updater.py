"""Проверка обновлений 3XUI-Shop и постановка задачи хостовому апдейтеру.

Веб-контейнер не имеет доступа к Docker-сокету. Он только пишет запрос
в общий каталог ``SHOP_UPDATER_DIR``; хостовый обработчик (systemd path unit
+ ``deploy/shop-updater.py``) забирает запрос, обновляет git-репозиторий и
пересобирает контейнер. Статус обработчик пишет обратно в тот же каталог.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from . import __version__, config

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 120
ERROR_CACHE_TTL_SECONDS = 30
STALE_RUNNING_SECONDS = 15 * 60
REQUEST_ID_RE = re.compile(r"^[a-f0-9]{16,64}$")
MAX_LOG_CHARS = 5000

_cache_lock = threading.Lock()
_memory_cache: dict[str, Any] = {"at": 0.0, "latest": None, "error": None}


class UpdateError(RuntimeError):
    """Ошибка постановки задачи обновления (показывается администратору)."""


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _state_dir() -> Path:
    return Path(config.UPDATER_DIR)


def _clean_commit(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{7,40}", raw):
        return raw
    return ""


def current_commit() -> str:
    """Коммит, из которого собран работающий контейнер (SHOP_BUILD_COMMIT)."""
    return _clean_commit(config.BUILD_COMMIT)


def repo_url() -> str:
    return f"https://github.com/{config.UPDATE_REPO}"


def _same_commit(current: str, latest: str) -> bool:
    if not current or not latest:
        return False
    if current == latest:
        return True
    if len(current) >= 7 and len(latest) >= 7:
        return current.startswith(latest) or latest.startswith(current)
    return False


def _public_latest(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    sha = _clean_commit(raw.get("sha") or raw.get("short") or "")
    if not sha:
        return None
    url = str(raw.get("url") or "")
    if not url.startswith("https://github.com/"):
        url = f"{repo_url()}/commit/{sha}"
    message = " ".join(str(raw.get("message") or "").split())[:160]
    return {
        "sha": sha,
        "short": sha[:12],
        "message": message,
        "date": str(raw.get("date") or ""),
        "url": url,
    }


def _fetch_latest() -> dict[str, Any]:
    url = f"https://api.github.com/repos/{config.UPDATE_REPO}/commits/{config.UPDATE_BRANCH}"
    response = requests.get(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "3XUI-Shop-Updater",
        },
        timeout=5,
    )
    response.raise_for_status()
    payload = response.json()
    commit = payload.get("commit") or {}
    committer = commit.get("committer") or commit.get("author") or {}
    latest = _public_latest(
        {
            "sha": payload.get("sha"),
            "message": commit.get("message"),
            "date": committer.get("date") or "",
            "url": payload.get("html_url"),
        }
    )
    if not latest:
        raise ValueError("GitHub вернул ответ без SHA коммита")
    return latest


def _cache_file() -> Path:
    return _state_dir() / "update-cache.json"


def _read_cache_file() -> dict[str, Any] | None:
    try:
        payload = json.loads(_cache_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _public_latest(payload.get("latest") if isinstance(payload, dict) else None)


def _write_cache_file(latest: dict[str, Any]) -> None:
    path = _cache_file()
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps({"latest": latest}, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def reset_cache() -> None:
    """Сбросить кэш проверки (используется тестами)."""
    with _cache_lock:
        _memory_cache.update({"at": 0.0, "latest": None, "error": None})


def check_for_update(force: bool = False) -> dict[str, Any]:
    """Вернуть информацию о текущей сборке и последнем коммите ветки обновлений."""
    now = time.time()
    with _cache_lock:
        cached = dict(_memory_cache)
    ttl = ERROR_CACHE_TTL_SECONDS if cached.get("error") else CACHE_TTL_SECONDS
    if not force and cached["at"] and now - cached["at"] < ttl:
        latest = cached["latest"]
        error = cached["error"]
    else:
        latest = None
        error = None
        try:
            latest = _fetch_latest()
        except Exception as exc:  # noqa: BLE001 - ошибка сети не должна ронять админку
            logger.warning("Не удалось проверить обновления: %s", type(exc).__name__)
            error = "Не удалось проверить обновления на GitHub. Попробуйте позже."
        with _cache_lock:
            _memory_cache.update({"at": now, "latest": latest, "error": error})
        if latest:
            _write_cache_file(latest)

    current = current_commit()
    return {
        "ok": error is None,
        "error": error,
        "current": current,
        "current_short": current[:12],
        "version": __version__,
        "latest": latest,
        "available": bool(latest and not _same_commit(current, latest["sha"])),
        "branch": config.UPDATE_BRANCH,
        "repo_url": repo_url(),
        "checked_at": _iso_now(),
    }


def is_configured() -> bool:
    """Может ли веб-контейнер передать запрос хостовому обработчику."""
    directory = _state_dir()
    try:
        return directory.is_dir() and os.access(directory, os.W_OK | os.X_OK)
    except OSError:
        return False


def _read_status_file() -> dict[str, Any]:
    try:
        payload = json.loads((_state_dir() / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def read_status() -> dict[str, Any]:
    """Сырой статус последнего обновления (для страницы админки)."""
    return _read_status_file()


def read_log_tail(limit: int = MAX_LOG_CHARS) -> str:
    try:
        raw = (_state_dir() / "last-update.log").read_bytes()
    except OSError:
        return ""
    return raw[-limit:].decode("utf-8", errors="replace").strip()


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def public_status(raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Нормализованный статус последнего обновления."""
    if raw is None:
        raw = _read_status_file()
    state = str(raw.get("state") or "idle")
    message = str(raw.get("message") or "")
    if state in {"queued", "running"}:
        started = _parse_time(raw.get("started_at") or raw.get("requested_at"))
        if started is None or (datetime.now(timezone.utc) - started).total_seconds() > STALE_RUNNING_SECONDS:
            state = "error"
            message = (
                "Обработчик обновления не отвечает. Проверьте на хосте службу "
                "shop-updater.path и лог /opt/3xui-shop/updater/last-update.log."
            )
    requested_by = raw.get("requested_by")
    if isinstance(requested_by, dict):
        requested_by = {
            "username": str(requested_by.get("username") or "")[:80],
            "email": str(requested_by.get("email") or "")[:160],
        }
    else:
        requested_by = {}
    return {
        "state": state,
        "message": message,
        "request_id": str(raw.get("request_id") or ""),
        "started_at": str(raw.get("started_at") or ""),
        "finished_at": str(raw.get("finished_at") or ""),
        "from_commit": str(raw.get("from_commit") or ""),
        "to_commit": str(raw.get("to_commit") or ""),
        "requested_by": requested_by,
    }


def quick_state() -> dict[str, Any]:
    """Состояние для сайдбара: только чтение файлов, без запросов в сеть."""
    with _cache_lock:
        cached = dict(_memory_cache)
    latest = cached.get("latest") if cached.get("at") else None
    if not latest:
        latest = _read_cache_file()
    current = current_commit()
    status = public_status()
    return {
        "configured": is_configured(),
        "version": __version__,
        "build_commit": current,
        "build_short": current[:12],
        "available": bool(latest and not _same_commit(current, latest["sha"])),
        "latest": latest,
        "running": status["state"] in {"queued", "running"},
        "status": status["state"],
        "status_message": status["message"],
    }


def write_request(user: dict[str, Any], target_sha: str) -> str:
    """Поставить задачу обновления в общий каталог; вернуть id запроса."""
    directory = _state_dir()
    if not is_configured():
        raise UpdateError(
            "Автообновление не подключено на хосте: каталог обновлений недоступен для записи."
        )
    if public_status()["state"] in {"queued", "running"}:
        raise UpdateError("Обновление уже выполняется — дождитесь завершения.")
    request_id = secrets.token_hex(12)
    requested_by = {
        "username": str(user.get("username") or user.get("name") or "")[:80],
        "email": str(user.get("email") or "")[:160],
    }
    payload = {
        "request_id": request_id,
        "requested_at": _iso_now(),
        "requested_by": requested_by,
        "target_commit": _clean_commit(target_sha),
    }
    tmp = directory / f".request.{secrets.token_hex(4)}.tmp"
    final = directory / "request.json"
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, final)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise UpdateError("Не удалось передать запрос обработчику обновления.") from exc
    return request_id


def status_payload() -> dict[str, Any]:
    """JSON для опроса страницы обновления."""
    view = public_status()
    quick = quick_state()
    return {
        **view,
        "running": view["state"] in {"queued", "running"},
        "configured": quick["configured"],
        "available": quick["available"],
        "current": quick["build_commit"],
        "version": __version__,
    }
