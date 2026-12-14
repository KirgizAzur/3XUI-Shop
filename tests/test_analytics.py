from __future__ import annotations

from conftest import register

from shopweb import analytics, db


def test_admin_analytics_page_renders(app, client):
    register(client, "analytics-admin@test.local")
    admin = db.get_user_by_email("analytics-admin@test.local")
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1)
    response = client.get("/admin/analytics?period=30")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Воронка" in html
    assert "Выручка по дням" in html


def test_analytics_aggregates_completed_purchases(app):
    user, _ = db.create_user("analytics-buyer@test.local", "hash", "Buyer")
    assert user is not None
    host_id = db.create_host("Analytics host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(host_id, "Аналитика", 1, 100)
    db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=100,
        discount=0,
        total=100,
        plan_id=plan_id,
        host_id=host_id,
        status="completed",
        payment_method="manual",
        payment_id="analytics:test",
    )
    stats = analytics.build_analytics(30)
    assert stats["completed_purchases"] >= 1
    assert stats["revenue"] >= 100
    assert stats["series"]
