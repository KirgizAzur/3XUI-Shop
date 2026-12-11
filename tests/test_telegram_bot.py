from __future__ import annotations

from shopweb import telegram_bot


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
