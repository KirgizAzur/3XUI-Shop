from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db, subscription_extras, xui

INBOUNDS = [
    {"id": 1, "remark": "⚡VLESS 🇩🇪", "protocol": "vless", "port": 443, "enable": True},
    {"id": 24, "remark": "✨ Hysteria 🇩🇪", "protocol": "hysteria", "port": 3478, "enable": True},
    {"id": 42, "remark": "⚡VLESS 🇳🇱", "protocol": "vless", "port": 62283, "enable": True},
    {"id": 44, "remark": "✨ Hysteria 🇳🇱", "protocol": "hysteria", "port": 3478, "enable": True},
    {"id": 99, "remark": "🇺🇸 Лишний inbound", "protocol": "vless", "port": 443, "enable": True},
]


def _host_and_key(prefix: str, inbound_ids: str = "1,24,42,44"):
    host_id = db.create_host(
        f"{prefix} Host",
        "https://127.0.0.1:2053",
        "test-token",
        inbound_ids,
        subscription_base="https://sub.test/sub/{token}",
        server_label="Германия · Нидерланды",
        flag="DE,NL",
    )
    plan_id = db.create_plan(host_id, f"{prefix} план", 1, 299.0)
    return host_id, plan_id


def _register_admin(client, email: str):
    register(client, email)
    admin = db.get_user_by_email(email)
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1)
    return admin


def _create_key(user_id: int, host_id: int, plan_id: int, token: str) -> int:
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    return db.create_key(
        user_id=user_id,
        host_id=host_id,
        client_uuid=f"{token}-uuid",
        sub_token=token,
        email=f"{token}@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )


def test_inbound_country_and_protocol_detection():
    assert subscription_extras.flag_to_code("⚡VLESS 🇩🇪") == "DE"
    assert subscription_extras.flag_to_code("✨ Hysteria 🇳🇱") == "NL"
    assert subscription_extras.flag_to_code("без флага") == ""
    assert subscription_extras.resolve_country("⚡VLESS 🇩🇪") == ("DE", "Германия")
    assert subscription_extras.resolve_country("✨ Hysteria 🇳🇱") == ("NL", "Нидерланды")
    assert subscription_extras.resolve_country(
        "VLESS", {"flag": "DE", "server_label": "Германия"}
    ) == ("DE", "Германия")
    # У мультистранового хоста нельзя угадывать страну без флага или ручной метки.
    assert subscription_extras.resolve_country(
        "VLESS", {"flag": "DE,NL", "server_label": "Германия · Нидерланды"}
    ) == ("", "")
    assert subscription_extras.resolve_country(
        "VLESS", {}, {"country_code": "nl", "country_name": ""}
    ) == ("NL", "Нидерланды")
    assert subscription_extras.normalize_country_code("🇩🇪") == "DE"
    assert subscription_extras.normalize_country_code("de") == "DE"
    assert subscription_extras.protocol_label("hysteria") == "Hysteria"
    assert subscription_extras.protocol_label("amneziawg") == "AmneziaWG"


def test_extended_section_groups_protocols_by_country(app, client, monkeypatch):
    _register_admin(client, "extviewadmin@test.local")
    host_id, plan_id = _host_and_key("extview")
    owner, _ = db.create_user("extviewowner@test.local", "hash", "Владелец")
    assert owner is not None
    key_id = _create_key(int(owner["id"]), host_id, plan_id, "extview")
    monkeypatch.setattr(xui, "inbounds", lambda host: [dict(item) for item in INBOUNDS])

    response = client.get(f"/account/subscriptions/{key_id}")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "Расширенное подключение" in page
    assert "2 страны · 2 протокола" in page
    assert 'data-ext-country="DE"' in page
    assert 'data-ext-country="NL"' in page
    assert "Германия" in page and "Нидерланды" in page
    assert 'data-ext-protocol="vless"' in page
    assert 'data-ext-protocol="hysteria"' in page
    assert "VLESS · Германия" in page
    assert "Hysteria · Германия" in page
    assert "VLESS · Нидерланды" in page
    assert "Hysteria · Нидерланды" in page
    assert "127.0.0.1:443" in page
    assert "127.0.0.1:62283" in page
    assert "127.0.0.1:3478" in page
    assert "Скопировать ссылку подписки" in page
    assert "data-ext-open-qr" in page
    # Лишний inbound хоста не попал в подписку.
    assert "Лишний inbound" not in page
    assert 'data-ext-country="US"' not in page

    js = client.get("/static/js/app.js").get_data(as_text=True)
    assert "function initExtendedProtocols()" in js
    assert "initExtendedProtocols();" in js
    css = client.get("/static/css/app.css").get_data(as_text=True)
    assert ".ext-country-panel.is-active" in css
    assert ".ext-panel.is-active" in css
    assert "@keyframes extFadeIn" in css


def test_admin_can_set_country_and_hide_inbound(app, client, monkeypatch):
    admin = _register_admin(client, "extmapadmin@test.local")
    host_id, plan_id = _host_and_key("extmap")
    key_id = _create_key(int(admin["id"]), host_id, plan_id, "extmap")
    fake = [
        {"id": 1, "remark": "⚡VLESS", "protocol": "vless", "port": 443, "enable": True},
        {"id": 24, "remark": "✨ Hysteria", "protocol": "hysteria", "port": 3478, "enable": True},
        {"id": 42, "remark": "⚡VLESS 🇳🇱", "protocol": "vless", "port": 62283, "enable": True},
        {"id": 44, "remark": "✨ Hysteria 🇳🇱", "protocol": "hysteria", "port": 3478, "enable": True},
    ]
    monkeypatch.setattr(xui, "inbounds", lambda host: [dict(item) for item in fake])

    # Без флага и без ручной метки Германия не угадывается.
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert 'data-ext-country="DE"' not in page
    assert 'data-ext-country="NL"' in page

    admin_page = client.get(f"/admin/hosts/{host_id}").get_data(as_text=True)
    assert "Страны и протоколы inbound&#39;ов" in admin_page or "Страны и протоколы inbound'ов" in admin_page
    assert 'name="country_name_1"' in admin_page
    assert 'name="country_code_42"' in admin_page
    assert 'name="is_visible_44"' in admin_page

    response = client.post(
        f"/admin/hosts/{host_id}/inbounds",
        data={
            "inbound_id": ["1", "24", "42", "44"],
            "country_name_1": "Германия",
            "country_code_1": "DE",
            "sort_order_1": "10",
            "is_visible_1": "1",
            "country_name_24": "Германия",
            "country_code_24": "DE",
            "sort_order_24": "20",
            "is_visible_24": "1",
            "country_name_42": "Нидерланды",
            "country_code_42": "NL",
            "sort_order_42": "30",
            "is_visible_42": "1",
            "country_name_44": "Нидерланды",
            "country_code_44": "NL",
            "sort_order_44": "40",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert f"/admin/hosts/{host_id}" in response.headers["Location"]
    assert "#inbound-settings" in response.headers["Location"]
    saved = db.get_host_inbound_meta(host_id)
    assert saved[1]["country_name"] == "Германия"
    assert saved[44]["is_visible"] == 0

    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert 'data-ext-country="DE"' in page
    assert 'data-ext-country="NL"' in page
    assert "Hysteria · Германия" in page
    assert "Hysteria · Нидерланды" not in page
    assert "1 страна" in page


def test_extended_section_hidden_when_panel_unavailable(app, client, monkeypatch):
    admin = _register_admin(client, "extdownadmin@test.local")
    host_id, plan_id = _host_and_key("extdown")
    key_id = _create_key(int(admin["id"]), host_id, plan_id, "extdown")

    def fail(host):
        raise RuntimeError("panel is down")

    monkeypatch.setattr(xui, "inbounds", fail)
    page = client.get(f"/account/subscriptions/{key_id}")
    assert page.status_code == 200
    assert "Расширенное подключение" not in page.get_data(as_text=True)

    admin_page = client.get(f"/admin/hosts/{host_id}")
    assert admin_page.status_code == 200
    admin_html = admin_page.get_data(as_text=True)
    assert "Не удалось получить inbound" in admin_html
