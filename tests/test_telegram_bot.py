from __future__ import annotations

from shopweb import db, telegram_bot


def test_telegram_webhook_rejects_bad_secret(client):
    response = client.post("/telegram/webhook/not-a-secret", json={})
    assert response.status_code == 404


def test_telegram_webhook_accepts_correct_secret(client):
    response = client.post(
        f"/telegram/webhook/{telegram_bot.webhook_secret()}",
        json={},
    )
    assert response.status_code == 200
    assert response.get_json() == {"ok": True}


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
