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


def test_update_button_is_hidden_by_default_and_admin_only(app, client, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path, build=OLD_SHA)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest(OLD_SHA))
    register(client, "firstadmin@test.local")
    updater.check_for_update()
    page = client.get("/admin/").get_data(as_text=True)
    assert "admin-update-btn" not in page
    assert "Доступно обновление" not in page
    assert "admin-user-role" not in page
    assert "firstadmin@test.local" in page
    # Отдельной вкладки/страницы обновления больше нет.
    assert 'href="/admin/updates"' not in page
    assert client.get("/admin/updates").status_code == 404

    client.post("/logout")
    register(client, "regular@test.local")
    regular = client.get("/admin/").get_data(as_text=True)
    assert "admin-update-btn" not in regular
    assert client.post("/admin/updates/run").status_code == 403
    assert client.get("/admin/updates/status").status_code == 403


def test_update_button_appears_on_any_admin_page_when_new_version_exists(
    app, client, monkeypatch, tmp_path
):
    _configure(monkeypatch, tmp_path, build=OLD_SHA)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest(NEW_SHA))
    register(client, "upadmin@test.local", username="upadmin", name="Админ Обновлений")
    updater.check_for_update()
    page = client.get("/admin/users").get_data(as_text=True)
    assert "admin-update-btn" in page
    assert "Доступно обновление" in page
    assert "Обновить" in page
    assert '<span class="nav-count">1</span>' not in page
    assert "Сейчас 1.2.0" not in page
    assert NEW_SHA[:12] not in page
    assert "Вышла новая версия панели" not in page
    assert "admin-update-hint" not in page
    assert "admin-update-meta" not in page
    assert "admin-user-role" not in page
    assert "upadmin@test.local" in page
    assert "data-update-poll" not in page


def test_update_button_queues_request_and_returns_to_same_page(
    app, client, monkeypatch, tmp_path
):
    _configure(monkeypatch, tmp_path, build=OLD_SHA)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest(NEW_SHA))
    register(client, "upadmin@test.local", username="upadmin")
    updater.check_for_update()

    response = client.post(
        "/admin/updates/run", data={"next": "/admin/users?q=test"}, follow_redirects=False
    )
    assert response.status_code == 302
    location = response.headers["Location"]
    assert location.startswith("/admin/users?q=test&update_requested=")
    request_id = location.split("update_requested=", 1)[1]
    assert re.fullmatch(r"[a-f0-9]{24}", request_id)
    payload = json.loads((tmp_path / "request.json").read_text(encoding="utf-8"))
    assert payload["request_id"] == request_id
    assert payload["target_commit"] == NEW_SHA
    assert payload["requested_by"]["username"] == "upadmin"
    assert "password" not in json.dumps(payload).lower()

    pending = client.get(location).get_data(as_text=True)
    assert "data-update-poll" in pending
    assert 'data-request-id="' + request_id + '"' in pending
    assert "Устанавливаем обновление" in pending or "Доступно обновление" in pending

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

    # После перезапуска контейнера сборка уже новая — кнопка исчезает, показываем уведомление.
    monkeypatch.setattr(updater.config, "BUILD_COMMIT", NEW_SHA)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest(NEW_SHA))
    updater.reset_cache()
    updater.check_for_update()
    done = client.get("/admin/users?updated=1").get_data(as_text=True)
    assert "admin-update-btn" not in done
    assert "Обновление установлено — панель перезапущена и доступна." in done
    assert "admin-user-role" not in done


def test_update_run_does_nothing_when_already_latest(app, client, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path, build=NEW_SHA)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest(NEW_SHA))
    register(client, "latestadmin@test.local")
    updater.check_for_update()
    page = client.get("/admin/").get_data(as_text=True)
    assert "admin-update-btn" not in page
    assert "Доступно обновление" not in page
    response = client.post(
        "/admin/updates/run", data={"next": "/admin/"}, follow_redirects=True
    )
    assert response.status_code == 200
    assert "Установлена последняя версия" in response.get_data(as_text=True)
    assert not (tmp_path / "request.json").exists()


def test_update_run_requires_host_updater(app, client, monkeypatch, tmp_path):
    missing = tmp_path / "missing"
    _configure(monkeypatch, missing, build=OLD_SHA)
    monkeypatch.setattr(updater, "_fetch_latest", lambda: _latest(NEW_SHA))
    register(client, "nohelper@test.local")
    updater.check_for_update()
    page = client.get("/admin/").get_data(as_text=True)
    assert "Доступно обновление" in page
    assert "не подключено на хосте" in page
    assert "admin-update-btn" not in page
    response = client.post(
        "/admin/updates/run", data={"next": "/admin/"}, follow_redirects=True
    )
    assert response.status_code == 200
    assert "Автообновление не подключено на хосте" in response.get_data(as_text=True)
    assert not (missing / "request.json").exists()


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
