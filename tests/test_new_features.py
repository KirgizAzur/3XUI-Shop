from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from conftest import register

from shopweb import db
from shopweb.utils import subscription_code


def test_only_one_featured_plan_per_host(app):
    host_id = db.create_host("Feature host", "https://panel.test", "token", "1")
    first = db.create_plan(host_id, "Первый", 1, 20, is_featured=1)
    second = db.create_plan(host_id, "Второй", 1, 30, is_featured=1)
    assert db.get_plan(first)["is_featured"] == 0
    assert db.get_plan(second)["is_featured"] == 1


def test_landing_has_server_filter_instead_of_all_tariffs_link(app, client, host_with_plan):
    register(client, "serverfilter@test.local")
    html = client.get("/").get_data(as_text=True)
    assert "data-host-filter" in html
    assert "Все сервера" in html
    assert "Test Host" in html
    assert "Все тарифы" not in html


def test_day_plan_price_is_shown_per_duration(app, client):
    host_id = db.create_host("Day price host", "https://panel.test", "token", "1")
    db.create_plan(host_id, "7 дней", 1, 20, duration_value=7, duration_unit="day")
    html = client.get("/tariffs").get_data(as_text=True)
    assert "2,85 ₽ в день" in html
    assert "за 7 дней" in html


def test_featured_plan_is_chosen_manually(app, client):
    register(client, "featured@test.local")
    host_id = db.create_host("Featured host", "https://panel.test", "token", "1")
    db.create_plan(host_id, "Обычный", 1, 20)
    db.create_plan(host_id, "Избранный", 1, 30, is_featured=1)
    html = client.get("/tariffs").get_data(as_text=True)
    assert html.count("Выбор клиентов") == 1
    assert "Избранный" in html


def test_admin_host_form_has_delete_panel(app, client, host_with_plan):
    register(client, "hostadmin@test.local")
    host_id, _plan_id = host_with_plan
    html = client.get(f"/admin/hosts/{host_id}").get_data(as_text=True)
    assert "Удаление" in html
    assert "Удалить сервер" in html


def test_subscriptions_list_shows_traffic_and_devices(app, client, monkeypatch):
    from shopweb import xui

    register(client, "limitslist@test.local")
    user = db.get_user_by_email("limitslist@test.local")
    host_id = db.create_host("Limits list host", "https://panel.test", "token", "1")
    db.create_key(
        int(user["id"]), host_id, "uuid-limits-list", "limitslisttoken",
        "limitslist@test.local", "2030-01-01T00:00:00+00:00",
        device_limit=3, traffic_limit_gb=50,
    )
    monkeypatch.setattr(xui, "traffic_used", lambda host, email: int(8.4 * 1024 ** 3))
    monkeypatch.setattr(xui, "device_count", lambda host, email: 1)
    html = client.get("/account/subscriptions").get_data(as_text=True)
    assert 'class="key-progress-labels"' in html
    assert 'class="key-progress-combined"' in html
    assert "17%" in html
    assert "1 / 3" in html


def test_subscription_shows_traffic_and_devices(app, client, monkeypatch):
    from shopweb import xui

    register(client, "limitsview@test.local")
    user = db.get_user_by_email("limitsview@test.local")
    host_id = db.create_host("Limits host", "https://panel.test", "token", "1")
    key_id = db.create_key(
        int(user["id"]), host_id, "uuid-limits", "limitstoken",
        "limits@test.local", "2030-01-01T00:00:00+00:00",
        device_limit=3, traffic_limit_gb=50,
    )
    monkeypatch.setattr(xui, "traffic_used", lambda host, email: int(8.4 * 1024 ** 3))
    monkeypatch.setattr(xui, "device_count", lambda host, email: 1)
    html = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "8.40 / 50.00 ГБ" in html
    assert "1 / 3" in html


def test_subscription_renews_only_its_current_plan(app, client):
    register(client, "renewplan@test.local")
    user = db.get_user_by_email("renewplan@test.local")
    host_id = db.create_host("Renew host", "https://panel.test", "token", "1")
    current_plan = db.create_plan(
        host_id, "7 дней", 1, 20, duration_value=7, duration_unit="day",
    )
    other_plan = db.create_plan(
        host_id, "Другой тариф", 1, 50, duration_value=1, duration_unit="month",
    )
    key_id = db.create_key(
        int(user["id"]), host_id, "uuid-renew", "renewtoken",
        "renew@test.local", "2030-01-01T00:00:00+00:00", plan_id=current_plan,
    )
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert "Продлить текущий тариф" not in page

    renew = client.get(f"/account/subscriptions/{key_id}/renew")
    assert renew.status_code == 302
    assert f"/account/checkout/{current_plan}" in renew.headers["Location"]
    assert f"key_id={key_id}" in renew.headers["Location"]

    redirect = client.get(
        f"/account/checkout/{other_plan}?key_id={key_id}",
        follow_redirects=True,
    )
    assert "Продлить можно только текущий тариф" in redirect.get_data(as_text=True)


def test_admin_can_find_key_by_public_identifier(app, client, host_with_plan):
    register(client, "codesearch@test.local")
    user = db.get_user_by_email("codesearch@test.local")
    host_id, _plan_id = host_with_plan
    key_id = db.create_key(
        int(user["id"]), host_id, "uuid-search", "c3ab5b62cb24b427369f1856",
        "search@test.local", "2030-01-01T00:00:00+00:00",
    )
    keys, total = db.all_keys("KZ-C3AB5B")
    assert total == 1
    assert keys[0]["id"] == key_id
    page = client.get("/admin/keys?q=KZ-C3AB5B")
    html = page.get_data(as_text=True)
    assert page.status_code == 200
    assert "KZ-C3AB5B" in html
    assert "search@test.local" in html


def test_landing_has_no_bottom_cta(app, client):
    html = client.get("/").get_data(as_text=True)
    assert "Готовы к интернету без границ" not in html
    assert "cta-section" not in html


def test_theme_switch_from_admin(app, client):
    register(client, "theme@test.local")
    response = client.post(
        "/admin/settings?tab=general",
        data={
            "tab": "general",
            "brand_name": "Theme Shop",
            "theme": "dark",
            "theme_color": "pink",
        },
    )
    assert response.status_code in (200, 302)
    assert db.get_setting("theme") == "dark"
    assert db.get_setting("theme_color") == "pink"
    admin_html = client.get("/admin/settings?tab=general").get_data(as_text=True)
    assert 'name="theme"' in admin_html
    assert 'name="theme_color"' in admin_html
    assert "Классическая (Тёмная)" in admin_html
    assert 'value="dark"' in admin_html
    assert 'value="pink"' in admin_html
    html = client.get("/").get_data(as_text=True)
    assert 'data-theme="dark"' in html
    assert 'data-color="pink"' in html
    assert "hero-sakura-dark-pink.svg" in client.get("/static/css/app.css").get_data(as_text=True)
    assert "anime-page-character" not in client.get("/tariffs").get_data(as_text=True)
    admin_theme = client.get("/admin/settings?tab=general").get_data(as_text=True)
    assert 'data-theme="dark"' in admin_theme
    assert 'data-color="pink"' in admin_theme

    client.post(
        "/admin/settings?tab=general",
        data={
            "tab": "general",
            "brand_name": "Theme Shop",
            "theme": "unknown",
            "theme_color": "unknown",
        },
    )
    assert db.get_setting("theme") == "dark"
    assert db.get_setting("theme_color") == "blue"
    default_html = client.get("/").get_data(as_text=True)
    assert 'data-theme="dark"' in default_html
    assert 'data-color="blue"' in default_html
    assert "anime-page-character" not in client.get("/tariffs").get_data(as_text=True)

    client.post(
        "/admin/settings?tab=general",
        data={"tab": "general", "brand_name": "Theme Shop", "theme": "dark", "theme_color": "green"},
    )
    assert db.get_setting("theme_color") == "green"
    assert 'data-color="green"' in client.get("/").get_data(as_text=True)

    client.post(
        "/admin/settings?tab=general",
        data={"tab": "general", "brand_name": "Theme Shop", "theme": "light", "theme_color": "purple"},
    )
    assert db.get_setting("theme_color") == "purple"
    html = client.get("/").get_data(as_text=True)
    assert 'data-color="purple"' in html
    assert 'data-theme="light"' in html
    assert "anime-page-character" not in client.get("/tariffs").get_data(as_text=True)
    assert 'value="purple"' in client.get("/admin/settings?tab=general").get_data(as_text=True)
    assert "Классическая (Авто)" not in client.get("/admin/settings?tab=general").get_data(as_text=True)


def test_admin_navigation_links(app, client):
    register(client, "adminnav@test.local")
    html = client.get("/admin/").get_data(as_text=True)
    topbar = html.split("admin-topbar-actions", 1)[1].split("</header>", 1)[0]
    assert "admin/plans" not in topbar
    assert "admin/settings" not in topbar
    assert "Открыть сайт" not in html
    assert 'class="admin-user" href="/account/"' in html
    assert 'class="admin-logout"' not in html
    assert ">Выйти<" not in html


def test_account_dashboard_has_no_duplicate_balance_card(app, client):
    register(client, "balanceheader@test.local")
    html = client.get("/account/").get_data(as_text=True)
    assert 'class="account-balance"' not in html
    assert 'class="balance-chip"' in html
    assert "Вы администратор" not in html
    assert "Открыть админ-панель" not in html


def test_completed_order_does_not_poll_and_reload(app, client):
    register(client, "orderpoll@test.local")
    user = db.get_user_by_email("orderpoll@test.local")
    order = db.create_order(
        user_id=int(user["id"]), kind="topup", amount=100, discount=0, total=100,
        payment_method="balance", status="completed",
    )
    html = client.get(f"/account/order/{order['public_id']}").get_data(as_text=True)
    assert "data-order-poll" not in html


def test_pending_order_page_does_not_show_technical_expiry(app, client):
    register(client, "pendingorder@test.local")
    user = db.get_user_by_email("pendingorder@test.local")
    host_id = db.create_host("Pending host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id, "7 дней", 1, 20, duration_value=7, duration_unit="day",
        start_on_first_use=1,
    )
    key_id = db.create_key(
        int(user["id"]), host_id, "uuid-pending", "pendingtoken",
        "pending@test.local", "2036-12-07T14:54:24+00:00",
        pending_activation=1, pending_duration_value=7, pending_duration_unit="day",
    )
    order = db.create_order(
        user_id=int(user["id"]), kind="purchase", amount=20, discount=0, total=20,
        plan_id=plan_id, host_id=host_id, key_id=key_id, months=1,
        duration_value=7, duration_unit="day", payment_method="balance",
        status="completed",
    )
    html = client.get(f"/account/order/{order['public_id']}").get_data(as_text=True)
    assert "срок начнётся после первого подключения" in html
    assert "7 дней" in html
    assert "дек 2036" not in html


def test_only_one_active_support_ticket(app, client):
    register(client, "supportlimit@test.local")
    user = db.get_user_by_email("supportlimit@test.local")
    first_id = db.create_ticket(int(user["id"]), "Проблема", "Не подключается")
    assert first_id
    assert db.create_ticket(int(user["id"]), "Вторая", "Ещё одна проблема") is None

    page = client.get("/account/support").get_data(as_text=True)
    assert "У вас уже есть открытое обращение" in page
    assert "/account/support/new" not in page

    db.set_ticket_status(first_id, "closed")
    second_id = db.create_ticket(int(user["id"]), "Новая проблема", "После закрытия")
    assert second_id and second_id != first_id


def test_admin_plans_form_renders_extra_settings(app, client, host_with_plan):
    register(client, "plansadmin@test.local")
    host_id, _plan_id = host_with_plan
    db.create_plan(
        host_id, "Лимитный", 1, 100, device_limit=5,
        traffic_limit_gb=100, start_on_first_use=1,
    )
    response = client.get("/admin/plans")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Лимит устройств" in html
    assert "Лимит трафика за базовый срок, ГБ" in html
    assert "Старт после первого использования" in html
    assert 'name="option_unit"' in html
    assert 'name="option_value"' in html
    assert "Год" in html
    assert "старая цена" in html
    assert "Выбор клиентов" in html
    assert "100 ГБ" in html

    dashboard = client.get("/admin/")
    assert dashboard.status_code == 200
    assert "Импорт" in dashboard.get_data(as_text=True)


def test_order_embedded_widget_markup(app, client):
    register(client, "widget@test.local")
    user = db.get_user_by_email("widget@test.local")
    order = db.create_order(
        user_id=user["id"], kind="topup", amount=100, discount=0, total=100,
        payment_method="yookassa_embedded", status="created",
    )
    db.update_order(order["id"], payment_token="widget-token")
    page = client.get(f"/account/order/{order['public_id']}")
    html = page.get_data(as_text=True)
    assert "data-yookassa-widget" in html
    assert "widget-token" in html


def test_order_sbp_qr_page(app, client):
    register(client, "qrcode@test.local")
    user = db.get_user_by_email("qrcode@test.local")
    order = db.create_order(
        user_id=user["id"], kind="topup", amount=100, discount=0, total=100,
        payment_method="yookassa_sbp", status="created",
    )
    db.update_order(order["id"], payment_qr="https://qr.nspk.ru/test")
    page = client.get(f"/account/order/{order['public_id']}")
    assert page.status_code == 200
    assert "Оплата через СБП" in page.get_data(as_text=True)
    image = client.get(f"/account/order/{order['public_id']}/qr.png")
    assert image.status_code == 200
    assert image.mimetype == "image/png"


def test_homepage_has_action_buttons_without_trust_badges(app, client):
    html = client.get("/").get_data(as_text=True)
    assert 'href="#tariffs"' in html
    assert 'href="#how"' in html
    assert "Без логов" not in html
    assert "Telegram не обязателен" not in html
    assert "Выдача за секунды" not in html


def test_tariffs_have_no_payment_footnote(app, client):
    for path in ("/tariffs", "/"):
        html = client.get(path).get_data(as_text=True)
        assert "Оплата картой, СБП, криптовалютой" not in html
        assert "Цены указаны в рублях" not in html


def test_tariffs_have_no_header_nav_and_trust_badges(app, client):
    html = client.get("/tariffs").get_data(as_text=True)
    assert 'class="main-nav"' not in html
    assert "Мгновенная активация" not in html
    assert "Telegram не обязателен" not in html
    assert "Помощь с настройкой" not in html


def test_minimum_topup_is_one_ruble():
    from shopweb.views.account import MIN_TOPUP

    assert MIN_TOPUP == 1.0


def test_plan_card_shows_unlimited_and_start_after_purchase(app, client, host_with_plan):
    response = client.get("/tariffs")
    html = response.get_data(as_text=True)
    assert "Без лимита" in html
    assert "Безлимит" in html
    assert 'class="plan-spec-label"' not in html
    assert 'class="plan-start"' in html
    assert "Старт после покупки" in html
    assert "Срок подписки" not in html
    assert "Все популярные протоколы" not in html


def test_admin_creates_plan_with_custom_duration(app, client, host_with_plan):
    register(client, "durationadmin@test.local")
    host_id, _plan_id = host_with_plan
    response = client.post(
        "/admin/plans",
        data={
            "host_id": host_id,
            "name": "6 дней",
            "duration_value": "6",
            "duration_unit": "day",
            "price": "77",
            "is_active": "on",
            "is_featured": "on",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    created = next(plan for plan in db.list_plans(active_only=False) if plan["name"] == "6 дней")
    assert created["duration_value"] == 6
    assert created["duration_unit"] == "day"
    assert created["is_featured"] == 1
    tariffs = client.get("/tariffs")
    assert "6 дней" in tariffs.get_data(as_text=True)


def test_subscription_code_format():
    assert subscription_code("c3ab5b62cb24b427369f1856", 1) == "KZ-C3AB5B"
    assert subscription_code("", 7) == "KZ-000007"


def test_subscription_page_uses_short_identifier(app, client):
    register(client, "code@test.local")
    user = db.get_user_by_email("code@test.local")
    host_id = db.create_host("Code host", "https://panel.test", "token", "1")
    db.create_plan(host_id, "Месяц", 1, 40)
    key_id = db.create_key(
        user["id"], host_id, "uuid-code", "abcdef1234567890",
        "internal-code@user.local", "2030-01-01T00:00:00+00:00",
    )
    response = client.get(f"/account/subscriptions/{key_id}")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "KZ-ABCDEF" in html
    assert ">internal-code@user.local</dd>" not in html


def test_plan_extra_settings(app):
    host_id = db.create_host("Extra host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id,
        "Месяц",
        1,
        40,
        device_limit=3,
        traffic_limit_gb=50,
        start_on_first_use=1,
    )
    plan = db.get_plan(plan_id)
    assert plan["device_limit"] == 3
    assert plan["traffic_limit_gb"] == 50
    assert plan["start_on_first_use"] == 1


def test_admin_revenue_counts_topups_only(app, client):
    register(client, "revenue@test.local")
    user = db.get_user_by_email("revenue@test.local")
    db.create_order(
        user_id=user["id"], kind="topup", amount=500, discount=0, total=500,
        payment_method="yookassa", status="completed",
    )
    db.create_order(
        user_id=user["id"], kind="purchase", amount=40, discount=0, total=40,
        payment_method="yookassa", status="completed",
    )
    db.create_order(
        user_id=user["id"], kind="purchase", amount=40, discount=0, total=40,
        payment_method="balance", status="completed",
    )
    stats = db.admin_stats()
    assert stats["revenue"] == 540
    assert stats["topups"] == 500


def _copy_database(target: Path) -> None:
    source = sqlite3.connect(db.DB_PATH)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        source.close()
        destination.close()


def test_restore_database_from_upload(app, client):
    register(client, "restore@test.local")
    db.set_setting("brand_name", "Brand before restore")
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        backup_path = Path(handle.name)
    try:
        _copy_database(backup_path)
        db.set_setting("brand_name", "Brand after restore")
        with backup_path.open("rb") as handle:
            response = client.post(
                "/admin/restore",
                data={"database": (handle, "shop.db")},
                content_type="multipart/form-data",
                follow_redirects=False,
            )
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")
        assert db.get_setting("brand_name") == "Brand before restore"
    finally:
        backup_path.unlink(missing_ok=True)


def test_restore_rejects_non_sqlite(app, client):
    register(client, "restorebad@test.local")
    response = client.post(
        "/admin/restore",
        data={"database": (__import__("io").BytesIO(b"not a database"), "bad.db")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "не файл SQLite" in response.get_data(as_text=True)
