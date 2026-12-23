from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from conftest import register

from shopweb import connect_guide, db


def _make_admin(client, email="guideadmin@test.local"):
    register(client, email)
    user = db.get_user_by_email(email)
    assert user is not None
    db.update_user(int(user["id"]), is_admin=1)
    return user


def test_connect_page_available_without_apps(app, client):
    _make_admin(client)
    db.set_setting("connect_devices", "[]")
    db.set_setting("connect_apps", "[]")
    response = client.get("/connect")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Как подключиться" in html
    assert "Быстрое подключение" not in html
    assert "На странице подписки под ссылкой есть кнопки приложений" not in html
    assert 'class="panel connect-instruction-panel"' not in html
    assert "Откройте личный кабинет, перейдите к подписке" not in html
    assert "Приложения скоро появятся" in html
    admin_html = client.get("/admin/settings?tab=content").get_data(as_text=True)
    assert 'value="iPhone | iPad | macOS"' in admin_html
    assert 'value="Linux"' in admin_html
    assert 'value="Android TV"' in admin_html
    assert 'value="Apple TV"' in admin_html


def test_admin_can_save_connect_guides_for_devices(app, client):
    _make_admin(client)
    response = client.post(
        "/admin/settings?tab=content",
        data={
            "tab": "content",
            "connect_intro": "1. Скопируйте ссылку.\n2. Добавьте её в приложение.",
            "connect_device_1_name": "Android",
            "connect_device_1_app_1_name": "Happ",
            "connect_device_1_app_1_url": "https://example.com/happ",
            "connect_device_1_app_1_instruction": "Откройте Happ и добавьте ссылку подписки.",
            "connect_device_1_app_2_name": "v2rayTun",
            "connect_device_1_app_2_url": "https://example.com/v2raytun",
            "connect_device_1_app_2_instruction": "Вставьте ссылку и нажмите «Подключиться».",
            "connect_device_2_name": "Windows",
            "connect_device_2_app_1_name": "Happ Desktop",
            "connect_device_2_app_1_url": "https://example.com/happ-windows",
            "connect_device_2_app_1_instruction": "Установите Happ Desktop и импортируйте подписку.",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_setting("connect_intro").startswith("1. Скопируйте")
    assert "example.com/happ" in db.get_setting("connect_devices")

    public = client.get("/connect").get_data(as_text=True)
    assert 'class="panel connect-instruction-panel"' in public
    assert "1. Скопируйте ссылку." in public
    assert "Android" in public
    assert "Happ" in public
    assert "v2rayTun" in public
    assert "Откройте Happ и добавьте ссылку подписки." in public
    assert "Вставьте ссылку и нажмите «Подключиться»." in public
    assert "data-guide-help" in public
    assert "data-guide-text hidden" in public
    assert "Windows" in public
    assert 'href="https://example.com/happ"' in public
    assert "Скачать" in public

    admin_html = client.get("/admin/settings?tab=content").get_data(as_text=True)
    assert 'name="connect_app_1_name"' in admin_html
    assert 'name="connect_app_1_deeplink"' in admin_html
    assert 'name="connect_device_1_app_1_instruction"' in admin_html
    assert 'name="connect_device_2_app_1_url"' in admin_html
    assert 'name="connect_device_6_name"' in admin_html
    assert 'value="Linux"' in admin_html
    assert 'value="Happ"' in admin_html


def test_invalid_connect_url_is_not_saved(app, client):
    _make_admin(client, "guideadmin2@test.local")
    client.post(
        "/admin/settings?tab=content",
        data={
            "tab": "content",
            "connect_intro": "Инструкция",
            "connect_device_1_name": "Android",
            "connect_device_1_app_1_name": "Bad link",
            "connect_device_1_app_1_url": "javascript:alert(1)",
        },
        follow_redirects=True,
    )
    stored = db.get_setting("connect_devices")
    assert "javascript:" not in stored
    public = client.get("/connect").get_data(as_text=True)
    assert "javascript:" not in public
    assert "Bad link" in public


def test_subscription_page_shows_app_buttons_with_deep_links(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "subbuttons@test.local")
    user = db.get_user_by_email("subbuttons@test.local")
    assert user is not None
    db.set_setting(
        "connect_apps",
        connect_guide.dump_apps(
            [
                {"name": "Happ", "deeplink": "happ://add/{url}"},
                {"name": "Incy", "deeplink": "incy://import/{url}"},
                {
                    "name": "Karing",
                    "deeplink": "karing://install-config?url={url_encoded}&name={name_encoded}",
                },
                {"name": "", "deeplink": ""},
            ]
        ),
    )
    expiry = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
    key_id = db.create_key(
        user_id=int(user["id"]),
        host_id=host_id,
        client_uuid="buttons-uuid",
        sub_token="buttons-token",
        email="subbuttons@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert 'href="happ://add/https://sub.test/sub/buttons-token"' in page
    assert 'href="incy://import/https://sub.test/sub/buttons-token"' in page
    assert "karing://install-config?url=https%3A%2F%2Fsub.test%2Fsub%2Fbuttons-token" in page
    assert "> Happ</a>" in page or "Happ</a>" in page
    assert page.count('class="btn btn-ghost subscription-app-button"') == 3
    assert 'class="input mono" id="subscription-link"' in page
    assert 'data-sub-link-field' not in page
    assert 'data-sub-link-toggle' not in page
    assert 'sub-link-eye' not in page
    assert 'sub-link-input' not in page
    assert 'data-copy-from="#subscription-link"' in page
    assert "telegram.org" not in page
    assert "telegram-web-app.js" not in page
    open_urls = re.findall(r'data-app-open-url="([^"]+)"', page)
    assert len(open_urls) == 3
    assert all(url.startswith("https://shop.test/account/app/open/") for url in open_urls)
    external = client.get(open_urls[0].replace("https://shop.test", ""))
    assert external.status_code == 200
    external_html = external.get_data(as_text=True)
    assert "data-app-open-auto" in external_html
    assert 'data-app-deep-link="happ://add/https://sub.test/sub/buttons-token"' in external_html
    app_js = (Path(__file__).resolve().parents[1] / "src/shopweb/static/js/app.js").read_text(
        encoding="utf-8"
    )
    assert "web_app_open_link" in app_js
    assert "telegram.org" not in app_js


def test_default_content_is_seeded(app, client):
    assert db.get_setting("hero_title") == "Интернет без границ"
    assert db.get_setting("privacy_text").startswith("Мы храним только данные")
    assert db.get_setting("connect_intro") == ""
    devices_raw = db.get_setting("connect_devices")
    assert "На странице подписки нажмите кнопку" in devices_raw
    assert "Web Import" in devices_raw
    _make_admin(client, "contentdefaults@test.local")
    admin_html = client.get("/admin/settings?tab=content").get_data(as_text=True)
    assert 'name="connect_app_1_name"' in admin_html
    assert 'value="Happ"' in admin_html


def test_filled_connect_intro_survives_restart_and_saving(app, client):
    intro = (
        "Выберите приложение для вашего устройства ниже.\r\n"
        "Инструкция по приложению откроется при нажатии на кнопку [?]."
    )
    db.set_setting("connect_intro", intro)
    db.init_db()
    assert db.get_setting("connect_intro") == intro
    page = client.get("/connect").get_data(as_text=True)
    assert 'class="panel connect-instruction-panel"' in page
    assert "Инструкция по приложению откроется" in page

    _make_admin(client, "keepintro@test.local")
    client.post(
        "/admin/settings?tab=content",
        data={"tab": "content", "connect_intro": intro, "hero_title": "Новый заголовок"},
        follow_redirects=True,
    )
    assert db.get_setting("connect_intro") == intro
    db.init_db()
    assert db.get_setting("connect_intro") == intro
    page = client.get("/connect").get_data(as_text=True)
    assert 'class="panel connect-instruction-panel"' in page


def test_admin_can_save_global_apps(app, client):
    _make_admin(client, "globalapps@test.local")
    response = client.post(
        "/admin/settings?tab=content",
        data={
            "tab": "content",
            "connect_intro": "Инструкция",
            "connect_app_1_name": "Happ",
            "connect_app_1_deeplink": "happ://add/{url}",
            "connect_app_2_name": "Incy",
            "connect_app_2_deeplink": "incy://import/{url}",
            "connect_device_1_name": "Android",
            "connect_device_1_app_1_url": "https://example.com/happ",
            "connect_device_1_app_1_instruction": "Откройте Happ.",
            "connect_device_2_name": "Windows",
            "connect_device_2_app_1_url": "https://example.com/happ-win",
            "connect_device_2_app_1_instruction": "Откройте Happ для Windows.",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    apps = connect_guide.load_apps(db.get_setting("connect_apps"))
    assert [app["name"] for app in apps[:2]] == ["Happ", "Incy"]
    devices = connect_guide.load_devices(
        db.get_setting("connect_devices"), apps=apps
    )
    assert devices[0]["apps"][0]["name"] == "Happ"
    assert devices[1]["apps"][0]["name"] == "Happ"
    assert devices[1]["apps"][0]["url"] == "https://example.com/happ-win"
    page = client.get("/connect").get_data(as_text=True)
    assert "Incy" in page
    assert "example.com/happ-win" in page


def test_subscription_page_uses_configured_connect_guide(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "subguide@test.local")
    user = db.get_user_by_email("subguide@test.local")
    assert user is not None
    db.set_setting("connect_intro", "Скопируйте ссылку и добавьте её в приложение.")
    db.set_setting(
        "connect_devices",
        connect_guide.dump_devices(
            [
                {
                    "name": "Android",
                    "apps": [
                        {
                            "name": "TestVPN",
                            "url": "https://example.com/testvpn",
                            "instruction": "Установите TestVPN и вставьте ссылку.",
                        }
                    ],
                }
            ]
        ),
    )
    expiry = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
    key_id = db.create_key(
        user_id=int(user["id"]),
        host_id=host_id,
        client_uuid="guide-uuid",
        sub_token="guide-token",
        email="subguide@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "TestVPN" in page
    assert "Установите TestVPN и вставьте ссылку." in page
    assert 'href="https://example.com/testvpn"' in page
    assert "data-guide-help" in page
    assert "data-guide-text hidden" in page
