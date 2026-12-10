from __future__ import annotations

from shopweb import db


def test_sensitive_settings_encrypted_at_rest(app):
    db.set_setting("cryptobot_token", "super-secret-token")
    with db.connect() as conn:
        raw = conn.execute(
            "SELECT value FROM settings WHERE key = 'cryptobot_token'"
        ).fetchone()["value"]
    assert raw != "super-secret-token"
    assert raw.startswith("enc:v1:")
    assert db.get_setting("cryptobot_token") == "super-secret-token"
    assert db.get_settings()["cryptobot_token"] == "super-secret-token"


def test_defaults_present(app):
    settings = db.get_settings()
    assert settings["brand_name"]
    assert settings["manual_enabled"] == "0"
    assert settings["registration_enabled"] == "1"
