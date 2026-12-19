from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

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


def _configs() -> list[dict]:
    lines = "\n".join(
        [
            "vless://cfg-de-vless@127.0.0.1:443?type=tcp#⚡VLESS 🇩🇪",
            "hysteria2://cfg-de-hy@127.0.0.1:3478?sni=example.com#✨ Hysteria 🇩🇪",
            "vless://cfg-nl-vless@stream.srv2.example:443?type=tcp#⚡VLESS 🇳🇱",
            "hysteria2://cfg-nl-hy@127.0.0.1:3478?sni=example.com#✨ Hysteria 🇳🇱",
        ]
    )
    return subscription_extras.parse_subscription_configs(lines)


def _raw_panel_inbounds(email: str, client_uuid: str) -> list[dict]:
    return [
        {
            "id": 1,
            "remark": "⚡VLESS 🇩🇪",
            "protocol": "vless",
            "port": 443,
            "enable": True,
            "settings": {
                "encryption": "demo-encryption",
                "clients": [{"email": email, "id": client_uuid, "enable": True}],
            },
            "streamSettings": {
                "network": "xhttp",
                "security": "none",
                "externalProxy": [
                    {"dest": "de.example.com", "port": 443, "forceTls": "tls"}
                ],
                "xhttpSettings": {
                    "path": "/x",
                    "host": "de.example.com",
                    "mode": "packet-up",
                    "xPaddingBytes": "128-1024",
                    "sessionIDPlacement": "path",
                    "seqPlacement": "path",
                    "scMaxEachPostBytes": "90000",
                    "scMaxBufferedPosts": 30,
                    "uplinkHTTPMethod": "POST",
                },
            },
        },
        {
            "id": 24,
            "remark": "✨ Hysteria 🇩🇪",
            "protocol": "hysteria",
            "port": 3478,
            "enable": True,
            "settings": {
                "clients": [
                    {
                        "email": email,
                        "id": client_uuid,
                        "auth": "demo-auth-password",
                        "enable": True,
                    }
                ]
            },
            "streamSettings": {
                "network": "hysteria",
                "security": "tls",
                "hysteriaSettings": {"version": "2"},
                "tlsSettings": {
                    "serverName": "de.example.com",
                    "alpn": "['h3', 'h2', 'http/1.1']",
                    "settings": {"fingerprint": "firefox"},
                },
            },
        },
    ]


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


def test_subscription_configs_parse_and_map_to_inbounds(app):
    import base64

    lines = (
        "vless://uuid-de@example.com:443?security=reality&pbk=key#%E2%9A%A1VLESS%20%F0%9F%87%A9%F0%9F%87%AA\n"
        "hysteria2://pw@example.com:3478?sni=example.com#%E2%9C%A8%20Hysteria%20%F0%9F%87%A9%F0%9F%87%AA\n"
    )
    configs = subscription_extras.parse_subscription_configs(
        base64.b64encode(lines.encode()).decode()
    )
    assert [item["protocol"] for item in configs] == ["vless", "hysteria"]
    assert configs[0]["scheme"] == "vless"
    assert configs[0]["host"] == "example.com"
    assert configs[0]["port"] == 443
    assert configs[0]["country_code"] == "DE"
    assert configs[1]["scheme"] == "hysteria2"
    assert configs[1]["port"] == 3478
    assert configs[1]["country_code"] == "DE"
    assert subscription_extras.parse_subscription_configs("") == []

    host = {"id": 1, "panel_url": "https://127.0.0.1:2053", "inbound_ids": "1,24"}
    data = subscription_extras.build_extended(
        host,
        [
            {"id": 1, "remark": "⚡VLESS 🇩🇪", "protocol": "vless", "port": 443, "enable": True},
            {"id": 24, "remark": "✨ Hysteria 🇩🇪", "protocol": "hysteria", "port": 3478, "enable": True},
        ],
        configs,
    )
    assert data is not None
    protocols = data["countries"][0]["protocols"]
    assert [item["config"] for item in protocols] == [
        configs[0]["uri"],
        configs[1]["uri"],
    ]


def test_subscription_download_falls_back_to_public_host(app, monkeypatch):
    from shopweb import config as shop_config

    calls: list[tuple[str, str | None]] = []

    class GoodResponse:
        status_code = 200
        text = "vless://demo@example.com:443#DE"

    def fake_get(url, headers=None, **kwargs):
        calls.append((url, (headers or {}).get("Host")))
        if url.startswith("https://stream-edge-1.test/"):
            raise subscription_extras.requests.ConnectionError("internal alias")
        return GoodResponse()

    monkeypatch.setattr(subscription_extras.requests, "get", fake_get)
    monkeypatch.setattr(shop_config, "PUBLIC_URL", "https://lk.test")
    text = subscription_extras._download_subscription(
        "https://stream-edge-1.test/sanctuary-access/demo-token",
        {"verify_tls": 0},
    )
    assert text.startswith("vless://")
    assert len(calls) == 2
    assert calls[0][0].startswith("https://stream-edge-1.test/")
    assert calls[1][0].startswith("https://lk.test/sanctuary-access/")
    assert calls[1][1] == "stream-edge-1.test"


def test_extended_section_groups_protocols_by_country(app, client, monkeypatch):
    _register_admin(client, "extviewadmin@test.local")
    host_id, plan_id = _host_and_key("extview")
    owner, _ = db.create_user("extviewowner@test.local", "hash", "Владелец")
    assert owner is not None
    key_id = _create_key(int(owner["id"]), host_id, plan_id, "extview")
    monkeypatch.setattr(xui, "inbounds", lambda host: [dict(item) for item in INBOUNDS])
    monkeypatch.setattr(
        subscription_extras, "get_subscription_configs", lambda host, key: _configs()
    )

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
    assert "stream.srv2.example:443" in page
    assert "127.0.0.1:3478" in page
    assert "Скопировать ссылку подписки" not in page
    assert "data-ext-open-qr" not in page
    for token in ("cfg-de-vless", "cfg-de-hy", "cfg-nl-vless", "cfg-nl-hy"):
        assert token in page, token
    for inbound_id in (1, 24, 42, 44):
        assert f"/account/subscriptions/{key_id}/config-qr/{inbound_id}.png" in page
    assert page.count('class="qr-collapse ext-config-qr"') == 4
    assert "QR-код конфигурации VLESS · Германия" in page
    assert 'data-ext-config-value' in page
    assert 'id="ext-config-value-1-vless"' in page
    assert 'data-copy-from="#ext-config-value-1-vless"' in page
    assert "Скопировать конфиг VLESS" in page
    assert "QR-код конфига" in page
    assert page.count("data-copy-flash") == 4
    assert "ext-country-code" not in page
    assert 'class="flag-stack' in page
    assert "Сначала выберите страну, затем протокол" not in page
    assert "Страны и протоколы определяются по inbound" not in page
    assert "ext-sub" not in page
    assert "ext-foot" not in page
    assert 'class="card extended-card subscription-section" data-extended data-sub-section' in page
    assert 'data-section-toggle aria-expanded="false" aria-controls="extended-body"' in page
    assert 'id="extended-body" data-section-body aria-hidden="true" inert' in page
    assert "subscription-section is-open" not in page
    assert "Протокол уже входит в вашу ссылку подписки" not in page
    assert "Не удалось получить конфигурацию" not in page
    assert "ext-meta" not in page
    # Лишний inbound хоста не попал в подписку.
    assert "Лишний inbound" not in page
    assert 'data-ext-country="US"' not in page

    js = client.get("/static/js/app.js").get_data(as_text=True)
    assert "function initExtendedProtocols()" in js
    assert "initExtendedProtocols();" in js
    assert "function autoSizeConfigTextareas" in js
    assert "autoSizeConfigTextareas(section)" in js
    assert ("data-copy-flash" in js and "data-copy-icon-only" in js)
    assert "function initSubscriptionSections()" in js
    css = client.get("/static/css/app.css").get_data(as_text=True)
    assert ".ext-country-panel.is-active" in css
    assert ".ext-panel.is-active" in css
    assert "@keyframes extFadeIn" in css
    assert ".ext-qr-card" in css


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
    monkeypatch.setattr(
        subscription_extras, "get_subscription_configs", lambda host, key: _configs()
    )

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
    assert "cfg-de-hy" in page
    assert "cfg-nl-hy" not in page


def test_config_qr_encodes_specific_protocol_config(app, client, monkeypatch):
    host_id, plan_id = _host_and_key("extqr")
    register(client, "extqrowner@test.local")
    owner = db.get_user_by_email("extqrowner@test.local")
    assert owner is not None
    key_id = _create_key(int(owner["id"]), host_id, plan_id, "extqr")
    monkeypatch.setattr(xui, "inbounds", lambda host: [dict(item) for item in INBOUNDS])
    monkeypatch.setattr(
        subscription_extras, "get_subscription_configs", lambda host, key: _configs()
    )
    from shopweb.views import account as account_views

    captured: dict[str, str] = {}
    real_make = account_views.qrcode.make

    def capture_make(data, *args, **kwargs):
        captured["data"] = data
        return real_make(data, *args, **kwargs)

    monkeypatch.setattr(account_views.qrcode, "make", capture_make)
    response = client.get(f"/account/subscriptions/{key_id}/config-qr/1.png")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert captured["data"] == _configs()[0]["uri"]
    assert "sub.test" not in captured["data"]

    response = client.get(f"/account/subscriptions/{key_id}/config-qr/44.png")
    assert response.status_code == 200
    assert captured["data"] == _configs()[3]["uri"]

    # Чужой inbound/другой пользователь не могут получить QR.
    assert client.get(f"/account/subscriptions/{key_id}/config-qr/99.png").status_code == 404
    other = app.test_client()
    register(other, "extqrother@test.local")
    assert other.get(f"/account/subscriptions/{key_id}/config-qr/1.png").status_code in {
        403,
        404,
    }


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


def test_panel_fallback_builds_configs_when_subscription_empty(app, client, monkeypatch):
    host_id, plan_id = _host_and_key("extfallback", inbound_ids="1,24")
    register(client, "extfallbackowner@test.local")
    owner = db.get_user_by_email("extfallbackowner@test.local")
    assert owner is not None
    key_id = _create_key(int(owner["id"]), host_id, plan_id, "extfallback")
    key = db.get_key(key_id)
    assert key is not None
    raw = _raw_panel_inbounds(key["email"], key["client_uuid"])
    monkeypatch.setattr(xui, "inbounds", lambda host: [dict(item) for item in INBOUNDS])
    monkeypatch.setattr(xui, "raw_inbounds", lambda host: raw)
    monkeypatch.setattr(
        subscription_extras, "get_subscription_configs", lambda host, key: []
    )

    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Расширенное подключение" in page
    values = [
        html.unescape(value).strip()
        for value in re.findall(
            r'<textarea[^>]*data-ext-config-value[^>]*>(.*?)</textarea>', page, re.S
        )
    ]
    assert len(values) == 2
    vless = next(value for value in values if value.startswith("vless://"))
    hysteria = next(value for value in values if value.startswith("hysteria2://"))
    vless_url = urlparse(vless)
    assert vless_url.username == key["client_uuid"]
    assert vless_url.hostname == "de.example.com"
    assert vless_url.port == 443
    vless_query = parse_qs(vless_url.query)
    assert vless_query["type"] == ["xhttp"]
    assert vless_query["security"] == ["tls"]
    assert vless_query["encryption"] == ["demo-encryption"]
    assert vless_query["host"] == ["de.example.com"]
    assert vless_query["path"] == ["/x"]
    assert vless_query["mode"] == ["packet-up"]
    assert vless_query["x_padding_bytes"] == ["128-1024"]
    assert '"sessionPlacement":"path"' in vless_query["extra"][0]

    hysteria_url = urlparse(hysteria)
    assert hysteria_url.username == "demo-auth-password"
    assert hysteria_url.hostname == "de.example.com"
    assert hysteria_url.port == 3478
    hysteria_query = parse_qs(hysteria_url.query)
    assert hysteria_query["sni"] == ["de.example.com"]
    assert hysteria_query["security"] == ["tls"]
    assert hysteria_query["fp"] == ["firefox"]
    assert hysteria_query["alpn"] == ["h3,h2,http/1.1"]

    qr = client.get(f"/account/subscriptions/{key_id}/config-qr/1.png")
    assert qr.status_code == 200
    assert qr.mimetype == "image/png"


def test_extended_missing_config_shows_no_warning(app, client, monkeypatch):
    host_id, plan_id = _host_and_key("extnoconfig", inbound_ids="1")
    register(client, "extnoconfigowner@test.local")
    owner = db.get_user_by_email("extnoconfigowner@test.local")
    assert owner is not None
    key_id = _create_key(int(owner["id"]), host_id, plan_id, "extnoconfig")
    monkeypatch.setattr(xui, "inbounds", lambda host: [dict(item) for item in INBOUNDS])
    monkeypatch.setattr(
        subscription_extras, "get_subscription_configs", lambda host, key: []
    )
    monkeypatch.setattr(
        subscription_extras, "get_panel_configs", lambda host, key: {}
    )
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Расширенное подключение" in page
    assert "VLESS · Германия" in page
    assert "Не удалось получить конфигурацию" not in page
    assert "data-ext-config-value" not in page
    assert "QR-код конфига" not in page
