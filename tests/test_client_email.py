from __future__ import annotations

from conftest import register

from shopweb import db, provisioning, xui


def test_order_email_is_login_and_order_identifier():
    user = {"id": 1, "username": "KirgizAzur", "email": "kirgizazur@gmail.com"}
    order = {"public_id": "ord_0a59a02e0919396c"}
    expected = "KirgizAzur-ord0a59a02e0919396c@kirgiznet52.local"
    assert provisioning._order_email(user, "KirgizNet52", order) == expected
    assert provisioning._order_email(user, "KirgizNet52", order) == expected


def test_order_email_falls_back_to_email_local_part():
    user = {"id": 5, "username": "", "email": "Ivan.Petrov+shop@mail.ru"}
    order = {"public_id": "ord_0123456789abcdef"}
    email = provisioning._order_email(user, "KirgizNet52", order)
    assert email == "Ivan.Petrov-shop-ord0123456789abcdef@kirgiznet52.local"


def test_order_email_fits_64_chars_for_long_login():
    user = {"id": 7, "username": "a" * 32, "email": "long@example.com"}
    order = {"public_id": "ord_0123456789abcdef"}
    email = provisioning._order_email(user, "KirgizNet52", order)
    assert len(email) <= 64
    assert email.endswith("-ord0123456789abcdef@kirgiznet52.local")
    assert email.startswith("a")


def test_new_key_gets_login_based_client_email(app, client, monkeypatch):
    host_id = db.create_host("KirgizNet52", "https://panel.test", "token", "1")
    plan_id = db.create_plan(
        host_id, "Pro", 1, 100, device_limit=3,
        device_limit_type="hwid", traffic_limit_gb=500,
    )
    register(client, "buyer@test.local", username="BuyerLogin")
    user = db.get_user_by_email("buyer@test.local")
    db.adjust_balance(int(user["id"]), 500)
    calls: list[dict] = []
    monkeypatch.setattr(
        provisioning.xui,
        "upsert_client",
        lambda *args, **kwargs: calls.append(kwargs) or {"uuid": "u", "sub_token": "t"},
    )
    with client.session_transaction() as sess:
        sess["checkout_token"] = "email-format-token"
    response = client.post(
        f"/account/checkout/{plan_id}",
        data={
            "checkout_token": "email-format-token",
            "payment_method": "balance",
            "email": "buyer@test.local",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    provisioning.wait_for_fulfillment_idle()
    public_id = response.headers["Location"].rsplit("/", 1)[-1]
    order = db.get_order_by_public_id(public_id)
    assert order["status"] == "completed"
    key = db.get_key(int(order["key_id"]))
    token = "".join(ch for ch in public_id if ch.isalnum())[:20]
    expected = f"{user['username']}-{token}@kirgiznet52.local"
    assert expected.startswith("buyerlogin-")
    assert key["email"] == expected
    assert calls[-1]["email"] == expected


def test_rename_client_email_sends_only_new_email(monkeypatch):
    captured: dict = {}

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"success": True, "msg": "", "obj": None}

    def fake_request(host, method, path, **kwargs):
        captured.update(host=host, method=method, path=path, kwargs=kwargs)
        return Response()

    monkeypatch.setattr(xui, "_request", fake_request)
    host = {"panel_url": "https://panel.test", "panel_token": "token"}
    assert xui.rename_client_email(host, "old@kirgiznet52.local", "Login-ord123@kirgiznet52.local")
    assert captured["method"] == "POST"
    assert captured["path"] == "/clients/update/old%40kirgiznet52.local"
    assert captured["kwargs"]["json_body"] == {"email": "Login-ord123@kirgiznet52.local"}
