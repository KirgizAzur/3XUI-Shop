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
