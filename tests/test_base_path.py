from __future__ import annotations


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


def test_health_with_prefix(app, client):
    response = client.get(
        "/healthz",
        headers={"X-Forwarded-Prefix": "/shop"},
    )
    assert response.status_code == 200
    assert response.get_json()["ok"] is True
