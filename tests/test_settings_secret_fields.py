from __future__ import annotations

from conftest import register

from shopweb import db

SECRET_CASES = (
    ("general", "smtp_password", "smtp-secret-123", "Пароль"),
    ("telegram", "telegram_bot_token", "123456:ABCDEF-secret", "Токен бота"),
    ("payments", "yookassa_secret_key", "yk-secret-key", "Секретный ключ"),
    ("payments", "cryptobot_token", "crypto-token-123", "API-токен Crypto Pay"),
    ("payments", "heleket_api_key", "heleket-key-123", "API-ключ"),
    ("payments", "platega_api_key", "platega-key-123", "API-ключ (X-Secret)"),
)


def test_settings_secret_fields_are_prefilled_masked_with_eye(app, client):
    register(client, "secretsadmin@test.local")
    for _tab, name, value, _label in SECRET_CASES:
        db.set_setting(name, value)

    pages = {
        tab: client.get(f"/admin/settings?tab={tab}").get_data(as_text=True)
        for tab in ("general", "telegram", "payments")
    }
    for tab, name, value, label in SECRET_CASES:
        html = pages[tab]
        # Значение сохранено в поле, но оно password-типа и с кнопкой-глазиком.
        marker = f'type="password" name="{name}" value="{value}"'
        assert marker in html, (tab, name)
        after = html.split(f'name="{name}"', 1)[1]
        chunk = after.split("</div>", 1)[0]
        assert "data-toggle-password" in chunk, (tab, name)
        assert "input-icon" in html[max(0, html.index(f'name="{name}"') - 500):html.index(f'name="{name}"')], (tab, name)
        assert f"<span>{label}</span>" in html, (tab, label)
    # В общих настройках нет открытых password-полей без глазика.
    assert pages["general"].count("data-toggle-password") == 1
    assert pages["telegram"].count("data-toggle-password") == 1
    assert pages["payments"].count("data-toggle-password") == 4


def test_secret_setting_can_be_changed_from_masked_form(app, client):
    register(client, "secretsave@test.local")
    db.set_setting("telegram_bot_token", "old-token")
    page = client.get("/admin/settings?tab=telegram").get_data(as_text=True)
    assert 'value="old-token"' in page
    response = client.post(
        "/admin/settings?tab=telegram",
        data={"tab": "telegram", "telegram_bot_token": "new-token-456", "telegram_notifications_enabled": "1"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert db.get_setting("telegram_bot_token") == "new-token-456"
    page = client.get("/admin/settings?tab=telegram").get_data(as_text=True)
    assert 'type="password" name="telegram_bot_token" value="new-token-456"' in page
    assert "data-toggle-password" in page
