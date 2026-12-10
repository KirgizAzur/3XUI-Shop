from __future__ import annotations

from shopweb import payments


def base_settings(**overrides):
    settings = {
        "balance_enabled": "1",
        "manual_enabled": "1",
        "yookassa_enabled": "0",
        "yookassa_shop_id": "",
        "yookassa_secret_key": "",
        "cryptobot_enabled": "0",
        "cryptobot_token": "",
        "heleket_enabled": "0",
        "heleket_merchant_id": "",
        "heleket_api_key": "",
        "platega_enabled": "0",
        "platega_merchant_id": "",
        "platega_api_key": "",
    }
    settings.update(overrides)
    return settings


def test_manual_is_always_available():
    methods = [m["id"] for m in payments.available_methods(base_settings())]
    assert methods == ["manual"]


def test_balance_hidden_for_empty_wallet():
    methods = [m["id"] for m in payments.available_methods(base_settings(), {"balance": 0})]
    assert "balance" not in methods
    methods = [m["id"] for m in payments.available_methods(base_settings(), {"balance": 100})]
    assert methods[0] == "balance"


def test_providers_require_credentials():
    settings = base_settings(yookassa_enabled="1", cryptobot_enabled="1")
    methods = [m["id"] for m in payments.available_methods(settings)]
    assert "yookassa" not in methods
    assert "cryptobot" not in methods

    settings.update(
        yookassa_shop_id="shop",
        yookassa_secret_key="secret",
        cryptobot_token="token",
    )
    methods = [m["id"] for m in payments.available_methods(settings)]
    assert "yookassa" in methods
    assert "yookassa_sbp" not in methods
    assert "yookassa_embedded" not in methods
    assert "cryptobot" in methods


def test_method_names():
    assert payments.method_name("yookassa") == "ЮKassa"
    assert payments.method_name("unknown") == "unknown"


def test_heleket_signature_is_stable():
    body = b'{"amount":"10.00","currency":"RUB","order_id":"x"}'
    signature = payments._heleket_sign(body, "key")
    assert len(signature) == 32
    assert signature == payments._heleket_sign(body, "key")
    assert signature != payments._heleket_sign(body, "other")
