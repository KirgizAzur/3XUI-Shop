from __future__ import annotations

import pytest

from shopweb import db, payments


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def json(self):
        return self._payload


@pytest.fixture()
def order(app):
    user, _ = db.create_user("pay@test.local", "hash", "Плательщик")
    host_id = db.create_host("Host", "https://panel.test", "token", "1")
    plan_id = db.create_plan(host_id, "1 месяц", 1, 500)
    return db.create_order(
        user_id=user["id"], kind="purchase", amount=500, discount=0, total=500,
        plan_id=plan_id, host_id=host_id, months=1, email="pay@test.local",
    )


def settings_with(**values):
    current = db.get_settings()
    current.update(values)
    return current


def test_create_yookassa_payment(order, monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured.update(kwargs)
        return FakeResponse({
            "id": "yk-123",
            "status": "pending",
            "confirmation": {"confirmation_url": "https://yookassa.test/pay"},
        })

    monkeypatch.setattr(payments, "_post", fake_post)
    settings = settings_with(
        yookassa_enabled="1", yookassa_shop_id="shop", yookassa_secret_key="secret",
    )
    result = payments.create_payment(order, "yookassa", settings, "https://shop.test")
    assert result["payment_url"] == "https://yookassa.test/pay"
    assert result["payment_id"] == "yk-123"
    return_url = captured["json_body"]["confirmation"]["return_url"]
    assert return_url == f"https://shop.test/account/order/{order['public_id']}/return"
    fresh = db.get_order(order["id"])
    assert fresh["payment_id"] == "yk-123"
    assert fresh["payment_method"] == "yookassa"


def test_create_yookassa_embedded_payment(order, monkeypatch):
    def fake_post(url, **kwargs):
        assert kwargs["json_body"]["confirmation"]["type"] == "embedded"
        return FakeResponse({
            "id": "yk-emb-123",
            "status": "pending",
            "confirmation": {"type": "embedded", "confirmation_token": "emb-token"},
        })

    monkeypatch.setattr(payments, "_post", fake_post)
    settings = settings_with(
        yookassa_enabled="1", yookassa_shop_id="shop", yookassa_secret_key="secret",
    )
    result = payments.create_payment(order, "yookassa_embedded", settings, "https://shop.test")
    assert result["confirmation_token"] == "emb-token"
    fresh = db.get_order(order["id"])
    assert fresh["payment_token"] == "emb-token"
    assert fresh["payment_method"] == "yookassa_embedded"


def test_create_yookassa_sbp_payment(order, monkeypatch):
    def fake_post(url, **kwargs):
        assert kwargs["json_body"]["payment_method_data"] == {"type": "sbp"}
        assert kwargs["json_body"]["confirmation"] == {"type": "qr"}
        return FakeResponse({
            "id": "yk-qr-123",
            "status": "pending",
            "confirmation": {"type": "qr", "confirmation_data": "https://qr.nspk.ru/test"},
        })

    monkeypatch.setattr(payments, "_post", fake_post)
    settings = settings_with(
        yookassa_enabled="1", yookassa_shop_id="shop", yookassa_secret_key="secret",
    )
    result = payments.create_payment(order, "yookassa_sbp", settings, "https://shop.test")
    assert result["payment_id"] == "yk-qr-123"
    assert result["qr_data"] == "https://qr.nspk.ru/test"
    fresh = db.get_order(order["id"])
    assert fresh["payment_qr"] == "https://qr.nspk.ru/test"
    assert fresh["payment_method"] == "yookassa_sbp"


def test_create_cryptobot_payment(order, monkeypatch):
    monkeypatch.setattr(payments, "get_usdt_rub_rate", lambda settings=None: 100.0)
    monkeypatch.setattr(
        payments, "_post",
        lambda *args, **kwargs: FakeResponse({
            "ok": True,
            "result": {
                "invoice_id": 777,
                "bot_invoice_url": "https://t.me/CryptoBot?start=invoice",
            },
        }),
    )
    settings = settings_with(cryptobot_enabled="1", cryptobot_token="token")
    result = payments.create_payment(order, "cryptobot", settings, "https://shop.test")
    assert result["payment_id"] == "777"
    assert result["payment_url"].startswith("https://t.me/")


def test_create_platega_payment(order, monkeypatch):
    monkeypatch.setattr(
        payments, "_post",
        lambda *args, **kwargs: FakeResponse({
            "transactionId": "provider-transaction",
            "redirect": "https://pay.platega.test/qr",
        }),
    )
    settings = settings_with(
        platega_enabled="1", platega_merchant_id="merchant", platega_api_key="key",
    )
    result = payments.create_payment(order, "platega", settings, "https://shop.test")
    assert result["payment_url"] == "https://pay.platega.test/qr"
    assert len(result["payment_id"]) == 36


def test_create_heleket_payment(order, monkeypatch):
    monkeypatch.setattr(
        payments, "_post",
        lambda *args, **kwargs: FakeResponse({"state": 0, "result": {"url": "https://heleket.test/pay"}}),
    )
    settings = settings_with(
        heleket_enabled="1", heleket_merchant_id="merchant", heleket_api_key="key",
    )
    result = payments.create_payment(order, "heleket", settings, "https://shop.test")
    assert result["payment_url"] == "https://heleket.test/pay"
    assert result["payment_id"].startswith("hl_")


def test_manual_payment_sets_awaiting(order):
    settings = settings_with(manual_enabled="1")
    result = payments.create_payment(order, "manual", settings, "https://shop.test")
    assert result["manual"] is True
    fresh = db.get_order(order["id"])
    assert fresh["status"] == "awaiting_payment"
    assert fresh["payment_method"] == "manual"
