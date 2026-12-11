import base64
from io import BytesIO

from conftest import register

from shopweb import db

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_site_title_can_be_changed(app, client):
    register(client, "title@test.local")
    response = client.post(
        "/admin/settings?tab=general",
        data={
            "tab": "general",
            "brand_name": "Title Shop",
            "brand_subtitle": "VPN",
            "site_title": "Быстрый VPN и подписки",
            "theme": "dark",
            "theme_color": "blue",
        },
    )
    assert response.status_code in (200, 302)
    assert db.get_setting("site_title") == "Быстрый VPN и подписки"
    home = client.get("/").get_data(as_text=True)
    assert "<title>Title Shop — Быстрый VPN и подписки</title>" in home
    assert 'name="site_title"' in client.get("/admin/settings?tab=general").get_data(as_text=True)


def test_admin_upload_logo_background_and_subtitle(app, client):
    register(client, "brand@test.local")
    response = client.post(
        "/admin/settings?tab=general",
        data={
            "tab": "general",
            "brand_name": "Brand Shop",
            "brand_subtitle": "Мой VPN",
            "theme": "dark",
            "theme_color": "purple",
            "logo_image": (BytesIO(PNG_BYTES), "logo.png"),
            "background_image": (BytesIO(PNG_BYTES), "background.png"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code in (200, 302)
    logo = db.get_setting("logo_image")
    background = db.get_setting("background_image")
    assert logo and background
    home = client.get("/").get_data(as_text=True)
    assert "Мой VPN" in home
    assert "/media/" in home
    assert "has-custom-bg" in home
    assert client.get(f"/media/{logo}").status_code == 200
    assert client.get(f"/media/{background}").status_code == 200

    client.post(
        "/admin/settings?tab=general",
        data={
            "tab": "general",
            "brand_name": "Brand Shop",
            "brand_subtitle": "Мой VPN",
            "theme": "dark",
            "theme_color": "purple",
            "remove_logo_image": "on",
            "remove_background_image": "on",
        },
    )
    assert db.get_setting("logo_image") == ""
    assert db.get_setting("background_image") == ""


def test_invalid_brand_image_is_rejected(app, client):
    register(client, "badbrand@test.local")
    response = client.post(
        "/admin/settings?tab=general",
        data={
            "tab": "general",
            "brand_name": "Brand Shop",
            "brand_subtitle": "Мой VPN",
            "theme": "dark",
            "theme_color": "purple",
            "logo_image": (BytesIO(b"not an image"), "logo.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert db.get_setting("logo_image") == ""
    assert "PNG, JPEG или WebP" in response.get_data(as_text=True)
