from __future__ import annotations

from shopweb import db


def test_urls_include_forwarded_prefix(app, client):
    response = client.get(
        "/",
        headers={
            "X-Forwarded-Prefix": "/shop",
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "shop.test",
        },
    )
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert '/shop/static/css/app.css' in html
    assert 'href="/shop/tariffs"' in html
    assert 'href="/shop/register"' in html

    register_page = client.get(
        "/register",
        headers={"X-Forwarded-Prefix": "/shop", "X-Forwarded-Proto": "https"},
    )
    assert register_page.status_code == 200
    assert 'action="/shop/register"' in register_page.get_data(as_text=True)

    redirect = client.get(
        "/account/",
        headers={"X-Forwarded-Prefix": "/shop", "X-Forwarded-Proto": "https"},
    )
    assert redirect.status_code == 302
    assert redirect.headers["Location"].startswith("/shop/login")
    assert "next=/shop/account/" in redirect.headers["Location"]


def test_telegram_widget_url_uses_prefix(app, client):
    db.set_settings({
        "telegram_login_enabled": "1",
        "telegram_bot_token": "123:TEST",
        "telegram_bot_username": "prefix_shop_bot",
    })
    response = client.get(
        "/login",
        headers={
            "X-Forwarded-Prefix": "/shop",
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "shop.test",
        },
    )
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'data-telegram-login="prefix_shop_bot"' in html
    assert 'data-auth-url="https://shop.test/shop/auth/telegram"' in html
    assert "https://telegram.org" in response.headers["Content-Security-Policy"]


def test_health_with_prefix(app, client):
    response = client.get(
        "/healthz",
        headers={"X-Forwarded-Prefix": "/shop"},
    )
    assert response.status_code == 200
    assert response.get_json()["ok"] is True
