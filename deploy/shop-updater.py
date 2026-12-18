#!/usr/bin/env python3
"""Хостовый обработчик обновлений 3XUI-Shop.

Запускается systemd path unit при появлении /opt/3xui-shop/updater/request.json,
который создаёт админка сайта (только администратор). Скрипт работает от root на
хосте, но не принимает от веб-приложения никаких команд: он всегда делает
git fetch/ff-only merge ветки main, пересобирает Docker-образ и перезапускает
контейнер. При ошибке сборки или запуска возвращает предыдущий коммит.

Установка: см. README, раздел «Автообновление».
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

APP_DIR = Path(os.environ.get("SHOP_APP_DIR", "/opt/3xui-shop"))
STATE_DIR = Path(os.environ.get("SHOP_UPDATER_DIR", str(APP_DIR / "updater")))
CONTAINER = os.environ.get("SHOP_CONTAINER", "3xui-shop")
REQUEST = STATE_DIR / "request.json"
STATUS = STATE_DIR / "status.json"
LOG = STATE_DIR / "last-update.log"
LOCK = STATE_DIR / "update.lock"
REQUEST_ID_RE = re.compile(r"^[a-f0-9]{16,64}$")
BUILD_TIMEOUT = 1200
HEALTH_TIMEOUT = 180


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def log(message: str) -> None:
    line = f"[{now()}] {message}"
    print(line, flush=True)
    try:
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def reset_log() -> None:
    try:
        LOG.write_text("", encoding="utf-8")
        os.chmod(LOG, 0o644)
    except OSError:
        pass


def write_status(**fields: object) -> None:
    payload = {"request_id": "", "started_at": now(), **fields}
    tmp = STATE_DIR / f".status.{os.getpid()}.tmp"
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, STATUS)
    except OSError as exc:
        log(f"Не удалось записать статус: {exc}")
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def run(cmd: list[str], *, cwd: Path | None = None, timeout: int = 120, env: dict | None = None, label: str = "") -> subprocess.CompletedProcess[str]:
    log(f"$ {' '.join(cmd)}")
    try:
        result = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        for chunk in (out, err):
            if chunk:
                log(chunk.strip()[-6000:])
        log(f"{label or 'Команда'} превысила лимит времени ({timeout} с)")
        return subprocess.CompletedProcess(cmd, 124, out, f"timeout after {timeout}s")
    for chunk in (result.stdout or "", result.stderr or ""):
        if chunk.strip():
            log(chunk.strip()[-8000:])
    return result


def git(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return run(["git", *args], cwd=APP_DIR, timeout=timeout)


def short(sha: str) -> str:
    return (sha or "").strip()[:12]


def compose(args: list[str], env: dict, timeout: int = BUILD_TIMEOUT) -> subprocess.CompletedProcess[str]:
    files = ["-f", "docker-compose.yml"]
    override = APP_DIR / "docker-compose.portainer.yml"
    if override.exists():
        files += ["-f", "docker-compose.portainer.yml"]
    return run(["docker", "compose", *files, *args], cwd=APP_DIR, env=env, timeout=timeout, label="Docker Compose")


def container_healthy() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "inspect", "--format", "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}", CONTAINER],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception:  # noqa: BLE001
        return False
    if proc.returncode != 0:
        return False
    return proc.stdout.strip() == "running healthy"


def wait_healthy(seconds: int = HEALTH_TIMEOUT) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if container_healthy():
            return True
        time.sleep(2)
    return False


def finish(state: str, message: str, request_id: str, requested_by: dict, *, started_at: str, from_commit: str = "", to_commit: str = "") -> int:
    log(f"РЕЗУЛЬТАТ: {state}: {message}")
    write_status(
        state=state,
        message=message,
        request_id=request_id,
        requested_by=requested_by,
        started_at=started_at,
        finished_at=now(),
        from_commit=short(from_commit),
        to_commit=short(to_commit),
    )
    return 0 if state == "success" else 1


def main() -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_fh = (LOCK).open("w")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("Другой процесс обновления уже выполняется — запрос оставлен без изменений.")
        return 0
    if not REQUEST.exists():
        return 0

    started_at = now()
    try:
        raw = json.loads(REQUEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        REQUEST.unlink(missing_ok=True)
        write_status(state="error", message="Некорректный файл запроса обновления.", requested_by={}, started_at=started_at, finished_at=now())
        return 1
    request_id = str(raw.get("request_id") or "") if isinstance(raw, dict) else ""
    if not REQUEST_ID_RE.fullmatch(request_id):
        REQUEST.unlink(missing_ok=True)
        write_status(state="error", message="Некорректный идентификатор запроса обновления.", requested_by={}, started_at=started_at, finished_at=now())
        return 1
    raw_user = raw.get("requested_by") if isinstance(raw.get("requested_by"), dict) else {}
    requested_by = {
        "username": str(raw_user.get("username") or "")[:80],
        "email": str(raw_user.get("email") or "")[:160],
    }
    REQUEST.unlink(missing_ok=True)
    reset_log()
    log(f"Получен запрос обновления {request_id} от {requested_by.get('username') or 'admin'}")

    def fail(message: str, *, from_commit: str = "", to_commit: str = "") -> int:
        return finish("error", message, request_id, requested_by, started_at=started_at, from_commit=from_commit, to_commit=to_commit)

    if not (APP_DIR / ".git").exists():
        return fail("Каталог приложения не является git-репозиторием.")
    write_status(state="running", message="Проверяем обновления на GitHub…", request_id=request_id, requested_by=requested_by, started_at=started_at)

    if git(["status", "--porcelain", "--untracked-files=no"]).stdout.strip():
        return fail("В репозитории есть локальные изменения — автообновление остановлено, чтобы их не потерять.")
    head = git(["rev-parse", "HEAD"])
    if head.returncode != 0:
        return fail("Не удалось определить текущий коммит репозитория.")
    from_full = head.stdout.strip()
    from_short = short(from_full)

    fetched = git(["fetch", "--prune", "origin", "main"], timeout=180)
    if fetched.returncode != 0:
        return fail("Не удалось получить обновления из GitHub.", from_commit=from_short)
    remote = git(["rev-parse", "origin/main"])
    if remote.returncode != 0:
        return fail("Не удалось определить последний коммит ветки main.", from_commit=from_short)
    to_full = remote.stdout.strip()
    to_short = short(to_full)

    if to_full == from_full:
        return finish("success", "Установлена последняя версия — пересборка не требуется.", request_id, requested_by, started_at=started_at, from_commit=from_short, to_commit=to_short)

    write_status(state="running", message=f"Скачиваем обновление {to_short}…", request_id=request_id, requested_by=requested_by, started_at=started_at, from_commit=from_short, to_commit=to_short)
    merged = git(["merge", "--ff-only", "origin/main"], timeout=180)
    if merged.returncode != 0:
        git(["reset", "--hard", from_full])
        return fail("Не удалось применить обновление (fast-forward). Текущая версия сохранена.", from_commit=from_short, to_commit=to_short)

    env = os.environ.copy()
    env["SHOP_BUILD_COMMIT"] = to_full
    write_status(state="running", message=f"Пересобираем панель {to_short} и перезапускаем контейнер…", request_id=request_id, requested_by=requested_by, started_at=started_at, from_commit=from_short, to_commit=to_short)
    built = compose(["up", "-d", "--build", "--force-recreate"], env)
    if built.returncode != 0:
        log("Сборка/перезапуск не удались — возвращаем предыдущий коммит в git.")
        git(["reset", "--hard", from_full])
        return fail("Не удалось собрать или перезапустить контейнер. Текущая версия продолжает работать, подробности в журнале.", from_commit=from_short, to_commit=to_short)

    if wait_healthy():
        return finish("success", "Обновление установлено. Панель перезапущена и доступна.", request_id, requested_by, started_at=started_at, from_commit=from_short, to_commit=to_short)

    # Новая версия не поднялась: пробуем вернуть предыдущую сборку и контейнер.
    log(f"Контейнер не стал healthy за {HEALTH_TIMEOUT} с — выполняем откат на {from_short}.")
    write_status(state="running", message=f"Новая версия не запустилась — возвращаем {from_short}…", request_id=request_id, requested_by=requested_by, started_at=started_at, from_commit=from_short, to_commit=to_short)
    git(["reset", "--hard", from_full])
    env["SHOP_BUILD_COMMIT"] = from_full
    rolled = compose(["up", "-d", "--build", "--force-recreate"], env)
    if rolled.returncode == 0 and wait_healthy():
        return fail(f"Новая версия {to_short} не запустилась; выполнен откат на {from_short}. Текущая версия работает.", from_commit=from_short, to_commit=to_short)
    return fail("Новая версия не запустилась, и автоматический откат не удался. Проверьте контейнер вручную на хосте.", from_commit=from_short, to_commit=to_short)


if __name__ == "__main__":
    sys.exit(main())
