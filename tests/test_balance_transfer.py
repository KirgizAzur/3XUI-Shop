from __future__ import annotations

from conftest import register

from shopweb import db


def _make_users(client):
    register(client, "sender@test.local", name="Отправитель")
    sender = db.get_user_by_email("sender@test.local")
    assert sender is not None
    recipient, _ = db.create_user(
        "recipient@test.local",
        "unused-password-hash",
        name="Получатель",
        username="recipient",
    )
    assert recipient is not None
    db.set_balance(int(sender["id"]), 500)
    db.set_balance(int(recipient["id"]), 50)
    return sender, recipient


def test_user_can_transfer_balance(app, client):
    sender, recipient = _make_users(client)
    balance_page = client.get("/account/balance").get_data(as_text=True)
    assert "Перевести пользователю" in balance_page
    assert 'name="recipient"' in balance_page
    response = client.post(
        "/account/balance/transfer",
        data={
            "recipient": "@recipient",
            "amount": "125.50",
            "comment": "На тариф",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert db.get_user(int(sender["id"]))["balance"] == 374.5
    assert db.get_user(int(recipient["id"]))["balance"] == 175.5

    sender_tx = db.user_transactions(int(sender["id"]), 5)
    recipient_tx = db.user_transactions(int(recipient["id"]), 5)
    assert sender_tx[0]["kind"] == "transfer_out"
    assert sender_tx[0]["amount"] == 125.5
    assert "Получатель: recipient" in (sender_tx[0]["meta"] or "")
    assert recipient_tx[0]["kind"] == "transfer_in"
    assert recipient_tx[0]["amount"] == 125.5
    assert "Отправитель:" in (recipient_tx[0]["meta"] or "")


def test_transfer_rejects_self_unknown_and_insufficient(app, client):
    sender, recipient = _make_users(client)
    before = db.get_user(int(sender["id"]))["balance"]

    self_response = client.post(
        "/account/balance/transfer",
        data={"recipient": sender["email"], "amount": "10"},
        follow_redirects=True,
    )
    assert "самому себе" in self_response.get_data(as_text=True)

    unknown_response = client.post(
        "/account/balance/transfer",
        data={"recipient": "nobody@test.local", "amount": "10"},
        follow_redirects=True,
    )
    assert "не найден" in unknown_response.get_data(as_text=True)

    poor_response = client.post(
        "/account/balance/transfer",
        data={"recipient": recipient["email"], "amount": "9999"},
        follow_redirects=True,
    )
    assert "недостаточно" in poor_response.get_data(as_text=True)

    assert db.get_user(int(sender["id"]))["balance"] == before
    assert db.get_user(int(recipient["id"]))["balance"] == 50
