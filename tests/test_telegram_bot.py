from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from conftest import register

from shopweb import db, notifications, telegram_app, telegram_bot


def test_telegram_webhook_rejects_bad_secret(client):
    response = client.post("/telegram/webhook/not-a-secret", json={})
    assert response.status_code == 404


def test_telegram_webhook_accepts_correct_secret(client):
    secret = telegram_bot.webhook_secret()
    response = client.post(
        f"/telegram/webhook/{secret}",
        json={},
        headers={"X-Telegram-Bot-Api-Secret-Token": secret},
    )
    assert response.status_code == 200
    assert response.get_json() == {"ok": True}


def test_telegram_webhook_rejects_missing_secret_header(client):
    response = client.post(
        f"/telegram/webhook/{telegram_bot.webhook_secret()}",
        json={},
    )
    assert response.status_code == 403


def _signed_webapp_data(token: str, telegram_id: int = 777001) -> str:
    values = {
        "auth_date": str(int(time.time())),
        "query_id": "test-query",
        "user": json.dumps(
            {"id": telegram_id, "first_name": "Mini", "username": "mini_user"},
            ensure_ascii=False,
        ),
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def test_telegram_mini_app_signature_and_login(app, client, monkeypatch):
    token = "123456:TEST_BOT_TOKEN"
    db.set_setting("telegram_bot_token", token)
    db.set_setting("telegram_notifications_enabled", "0")
    init_data = _signed_webapp_data(token)
    login_hints: list[str] = []
    monkeypatch.setattr(
        notifications,
        "notify_login",
        lambda user, ip, ua, device_hint="": login_hints.append(device_hint),
    )
    assert telegram_app._verify_init_data(init_data)["id"] == 777001
    assert telegram_app._verify_init_data(init_data + "x") is None

    page = client.get("/telegram-app")
    assert page.status_code == 200
    assert "Открываем личный кабинет" in page.get_data(as_text=True)
    response = client.post(
        "/telegram-app/auth", json={"init_data": init_data}
    )
    assert response.status_code == 200
    assert login_hints == ["telegram_mini_app"]
    data = response.get_json()
    assert data["ok"] is True
    assert data["redirect"].endswith("/account/")
    user = db.get_user_by_telegram_id(777001)
    assert user is not None


def test_telegram_settings_are_separate_tab(app, client):
    register(client, "tgsettings@test.local")
    owner = db.get_user_by_email("tgsettings@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    page = client.get("/admin/settings?tab=telegram")
    html = page.get_data(as_text=True)
    assert "Telegram-бот" in html
    assert 'name="telegram_bot_token"' in html
    assert 'name="telegram_admin_user_id"' in html
    general = client.get("/admin/settings?tab=general").get_data(as_text=True)
    assert 'name="telegram_bot_token"' not in general


def test_telegram_balance_purchase_creates_subscription(app, monkeypatch, host_with_plan):
    host_id, plan_id = host_with_plan
    user, _ = db.create_user(
        "telegram-buyer@test.local",
        "unused-password-hash",
        name="Telegram Buyer",
        username="tg_buyer",
    )
    db.set_balance(int(user["id"]), 500)
    user = db.get_user(int(user["id"]))
    messages = []
    monkeypatch.setattr(telegram_bot, "send_message", lambda *args, **kwargs: messages.append(args))
    monkeypatch.setattr(
        "shopweb.provisioning.xui.upsert_client",
        lambda *args, **kwargs: {"uuid": "tg-buy-uuid", "sub_token": "tg-buy-sub"},
    )

    telegram_bot._purchase(12345, user, "balance", plan_id)

    assert messages
    keys = db.user_keys(int(user["id"]))
    assert len(keys) == 1
    orders = db.user_orders(int(user["id"]), 10)
    assert orders[0]["status"] == "completed"
