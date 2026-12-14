from __future__ import annotations

from conftest import register

from shopweb import db, provisioning


def test_admin_can_configure_trial(app, client):
    host_id = db.create_host("Trial settings host", "https://panel.test", "token", "1")
    register(client, "trial-admin@test.local")
    admin = db.get_user_by_email("trial-admin@test.local")
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1)
    response = client.post(
        "/admin/settings?tab=trial",
        data={
            "tab": "trial",
            "trial_enabled": "on",
            "trial_host_id": str(host_id),
            "trial_duration_value": "5",
            "trial_duration_unit": "day",
            "trial_traffic_gb": "20",
            "trial_device_limit": "2",
            "trial_device_limit_type": "hwid",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    settings = db.get_settings()
    assert settings["trial_enabled"] == "1"
    assert settings["trial_host_id"] == str(host_id)
    assert settings["trial_duration_value"] == "5"
    assert settings["trial_traffic_gb"] == "20"
    assert settings["trial_device_limit_type"] == "hwid"



def test_trial_can_be_started_only_once(app, monkeypatch):
    user, _ = db.create_user("trial@test.local", "hash", "Пользователь")
    assert user is not None
    host_id = db.create_host("Trial host", "https://panel.test", "token", "1")
    db.set_settings(
        {
            "trial_enabled": "1",
            "trial_host_id": str(host_id),
            "trial_duration_value": "3",
            "trial_duration_unit": "day",
            "trial_traffic_gb": "10",
            "trial_device_limit": "1",
            "trial_device_limit_type": "ip",
            "trial_require_telegram": "0",
        }
    )
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: {"uuid": "trial-uuid", "sub_token": "trial-token"},
    )

    result = provisioning.start_trial(user)
    assert result["ok"] is True
    key = db.get_key(int(result["key_id"]))
    assert key is not None
    assert key["title"] == "Пробный период"
    assert key["is_trial"] == 1
    assert key["device_limit"] == 1
    assert key["traffic_limit_gb"] == 10
    fresh = db.get_user(int(user["id"]))
    assert fresh is not None
    assert fresh["trial_used_at"]

    second = provisioning.start_trial(fresh)
    assert second["ok"] is False
    assert "уже использовали" in second["error"]


def test_trial_requires_telegram_when_enabled(app):
    user, _ = db.create_user("trial-tg@test.local", "hash", "Пользователь")
    assert user is not None
    host_id = db.create_host("Trial Telegram host", "https://panel.test", "token", "1")
    db.set_settings(
        {
            "trial_enabled": "1",
            "trial_host_id": str(host_id),
            "trial_require_telegram": "1",
        }
    )
    info = provisioning.trial_availability(user)
    assert info["available"] is False
    assert "Telegram" in info["reason"]
