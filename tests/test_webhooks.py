from __future__ import annotations


def test_webhook_is_csrf_exempt(app, client):
    response = client.post(
        "/webhooks/yookassa",
        json={"event": "payment.canceled", "object": {"id": "nope"}},
    )
    assert response.status_code == 200


def test_webhook_health(client):
    assert client.get("/webhooks/health").status_code == 200


def test_robots(client):
    response = client.get("/robots.txt")
    assert response.status_code == 200
    assert b"Disallow: /admin/" in response.data
