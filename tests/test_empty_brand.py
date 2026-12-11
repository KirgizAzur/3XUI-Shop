from __future__ import annotations

from conftest import register

from shopweb import db


def test_empty_brand_fields_stay_empty_on_site(app, client):
    register(client, "emptybrand@test.local")
    owner = db.get_user_by_email("emptybrand@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    response = client.post(
        "/admin/settings?tab=general",
        data={
            "brand_name": "",
            "brand_tagline": "",
            "brand_subtitle": "",
            "site_title": "",
            "theme": "dark",
            "theme_color": "blue",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    for key in ("brand_name", "brand_tagline", "brand_subtitle", "site_title"):
        assert db.get_setting(key) == ""
    home = client.get("/").get_data(as_text=True)
    assert "VPN Shop" not in home
    assert "VPN-подписки с оплатой на сайте" not in home
    assert "VPN без границ — быстро, приватно, надёжно" not in home
