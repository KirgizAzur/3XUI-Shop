from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from conftest import register

from shopweb import updater

OLD_SHA = "a" * 40
NEW_SHA = "b" * 40


def _latest(sha: str = NEW_SHA) -> dict:
    return {
        "sha": sha,
        "short": sha[:12],
        "message": "Новая версия панели",
        "date": "2026-12-19T00:00:00Z",
        "url": f"https://github.com/KirgizAzur/3XUI-Shop/commit/{sha}",
    }


def _configure(monkeypatch, tmp_path: Path, build: str = OLD_SHA) -> Path:
    updater.reset_cache()
    monkeypatch.setattr(updater.config, "UPDATER_DIR", tmp_path)
    monkeypatch.setattr(updater.config, "BUILD_COMMIT", build)
    return tmp_path


def test_updates_page_is_admin_only(app, client, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    register(client, "firstadmin@test.local")
    client.post("/logout")
    register(client, "regular@test.local")
    response = client.get("/admin/updates")
    assert response.status_code == 403
    assert client.post("/admin/updates/run").status_code == 403
    assert client.get("/admin/updates/status").status_code == 403
    client.post("/logout")
    assert client.get("/admin/updates").status_code == 302


def test_update_page_shows_update_and_queues_request(app, client, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest())
    register(client, "upadmin@test.local", username="upadmin", name="Админ Обновлений")
    page = client.get("/admin/updates").get_data(as_text=True)
    assert "Доступно обновление" in page
    assert "Новая версия панели" in page
    assert NEW_SHA[:12] in page
    assert "Обновить" in page
    assert ">User<" in page
    assert "upadmin@test.local" in page
    assert 'href="/admin/updates"' in page

    response = client.post("/admin/updates/run", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/admin/updates?requested=")
    request_id = response.headers["Location"].split("requested=", 1)[1]
    assert re.fullmatch(r"[a-f0-9]{24}", request_id)
    payload = json.loads((tmp_path / "request.json").read_text(encoding="utf-8"))
    assert payload["request_id"] == request_id
    assert payload["target_commit"] == NEW_SHA
    assert payload["requested_by"]["username"] == "upadmin"
    assert "password" not in json.dumps(payload).lower()

    pending = client.get(response.headers["Location"]).get_data(as_text=True)
    assert "data-update-poll" in pending
    assert 'data-request-id="' + request_id + '"' in pending
    assert "Обновление запускается" in pending

    # Имитируем ответ хостового обработчика.
    (tmp_path / "status.json").write_text(
        json.dumps(
            {
                "state": "success",
                "message": "Обновление установлено. Панель перезапущена и доступна.",
                "request_id": request_id,
                "requested_by": payload["requested_by"],
                "started_at": "2026-12-19T00:00:00Z",
                "finished_at": "2026-12-19T00:01:00Z",
                "from_commit": OLD_SHA[:12],
                "to_commit": NEW_SHA[:12],
            }
        ),
        encoding="utf-8",
    )
    status = client.get("/admin/updates/status")
    assert status.status_code == 200
    data = status.get_json()
    assert data["state"] == "success"
    assert data["request_id"] == request_id
    assert data["running"] is False
    history = client.get("/admin/updates").get_data(as_text=True)
    assert "Обновление установлено" in history
    assert "Успешно" in history


def test_update_run_does_nothing_when_already_latest(app, client, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path, build=NEW_SHA)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest())
    register(client, "latestadmin@test.local")
    page = client.get("/admin/updates").get_data(as_text=True)
    assert "Последняя версия" in page
    assert "Установлена последняя версия" in page
    response = client.post("/admin/updates/run", follow_redirects=True)
    assert response.status_code == 200
    assert "Установлена последняя версия" in response.get_data(as_text=True)
    assert not (tmp_path / "request.json").exists()


def test_update_run_requires_host_updater(app, client, monkeypatch, tmp_path):
    _configure(monkeypatch, Path(tmp_path / "missing"))
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest())
    register(client, "nohelper@test.local")
    page = client.get("/admin/updates").get_data(as_text=True)
    assert "Автообновление не подключено на хосте" in page
    response = client.post("/admin/updates/run", follow_redirects=True)
    assert response.status_code == 200
    assert "Автообновление не подключено на хосте" in response.get_data(as_text=True)


def test_write_request_rejects_while_running(app, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    (tmp_path / "status.json").write_text(
        json.dumps(
            {
                "state": "running",
                "message": "Пересобираем…",
                "request_id": "c" * 24,
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(updater.UpdateError):
        updater.write_request({"username": "admin", "email": "a@b.c"}, NEW_SHA)
