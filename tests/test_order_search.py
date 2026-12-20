from __future__ import annotations

from conftest import register

from shopweb import db


def test_order_search_accepts_identifier_without_underscore(app, client):
    register(client, "ordersearch@test.local")
    user = db.get_user_by_email("ordersearch@test.local")
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=100,
        discount=0,
        total=100,
        payment_method="balance",
        status="completed",
    )
    full = order["public_id"]
    assert full.startswith("ord_")
    compact = full.replace("_", "")

    for query in (full, compact, compact.lower(), compact.upper(), full[4:], compact[3:]):
        rows, total = db.list_orders(q=query)
        assert total == 1, query
        assert rows[0]["public_id"] == full

    page = client.get(f"/admin/orders?q={compact}")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert full in html

    rows, total = db.list_orders(q="ord_ffffffffffffffff")
    assert total == 0 and rows == []


def test_order_search_by_subscription_code(app, client):
    register(client, "kzsearch@test.local")
    user = db.get_user_by_email("kzsearch@test.local")
    host_id = db.create_host("KirgizNet52", "https://panel.test", "token", "1")
    plan_id = db.create_plan(host_id, "Pro", 1, 100)
    key_id = db.create_key(
        int(user["id"]),
        host_id,
        "uuid-kz",
        "a139e444ace8517da7638e2f",
        "kzclient@kirgiznet52.local",
        "2099-12-31T23:59:59+00:00",
        plan_id=plan_id,
    )
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=100,
        discount=0,
        total=100,
        plan_id=plan_id,
        host_id=host_id,
        key_id=key_id,
        payment_method="balance",
        status="completed",
    )
    for query in ("KZ-A139E4", "kz-a139e4", "A139E4"):
        rows, total = db.list_orders(q=query)
        assert total == 1, query
        assert rows[0]["public_id"] == order["public_id"]
        assert rows[0]["subscription_code"] == "KZ-A139E4"

    page = client.get("/admin/orders?q=KZ-A139E4")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert order["public_id"] in html
    assert "KZ-A139E4" in html

    detail = client.get(f"/admin/orders/{order['id']}")
    assert detail.status_code == 200
    detail_html = detail.get_data(as_text=True)
    assert "Идентификатор" in detail_html
    assert "KZ-A139E4" in detail_html


def test_archived_subscription_code_stays_searchable_without_key(app, client):
    register(client, "archivedkz@test.local")
    user = db.get_user_by_email("archivedkz@test.local")
    order = db.create_order(
        user_id=int(user["id"]),
        kind="purchase",
        amount=0,
        discount=0,
        total=0,
        payment_method="gift",
        status="completed",
    )
    assert order["key_id"] is None
    assert db.update_order(order["id"], subscription_code="KZ-63E48D")
    for query in ("KZ-63E48D", "kz-63e48d"):
        rows, total = db.list_orders(q=query)
        assert total == 1, query
        assert rows[0]["public_id"] == order["public_id"]
        assert rows[0]["subscription_code"] == "KZ-63E48D"
    page = client.get("/admin/orders?q=KZ-63E48D")
    html = page.get_data(as_text=True)
    assert order["public_id"] in html
    assert "KZ-63E48D" in html
    detail = client.get(f"/admin/orders/{order['id']}")
    detail_html = detail.get_data(as_text=True)
    assert "Идентификатор" in detail_html
    assert "KZ-63E48D" in detail_html
