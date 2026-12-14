from __future__ import annotations

from conftest import register

from shopweb import db, email_service, notifications


def _make_admin(client, email="supportadmin@test.local"):
    register(client, email)
    user = db.get_user_by_email(email)
    assert user is not None
    db.update_user(int(user["id"]), is_admin=1, telegram_id=700001)
    updated = db.get_user(int(user["id"]))
    assert updated is not None
    return updated


def test_new_ticket_notifies_admins(app, client, monkeypatch):
    register(client, "supportuser@test.local")
    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(
        notifications,
        "notify_support_new",
        lambda ticket, body: calls.append((int(ticket["id"]), body)),
    )
    response = client.post(
        "/account/support/new",
        data={"subject": "Не подключается VPN", "body": "Проблема с соединением на телефоне"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert calls and calls[0][1] == "Проблема с соединением на телефоне"
    ticket = db.get_ticket(calls[0][0])
    assert ticket is not None
    assert ticket["status"] == "open"


def test_user_reply_notifies_admins_and_reopens_ticket(app, client, monkeypatch):
    register(client, "supportreply@test.local")
    user = db.get_user_by_email("supportreply@test.local")
    assert user is not None
    ticket_id = db.create_ticket(int(user["id"]), "Тема", "Первое сообщение")
    assert ticket_id
    db.add_ticket_message(ticket_id, int(user["id"]), "Ответ админа", is_admin=True)

    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(
        notifications,
        "notify_support_user_reply",
        lambda ticket, body: calls.append((int(ticket["id"]), body)),
    )
    response = client.post(
        f"/account/support/{ticket_id}/reply",
        data={"body": "У меня всё ещё не работает"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert calls and calls[0][0] == ticket_id
    assert db.get_ticket(ticket_id)["status"] == "open"


def test_admin_reply_notifies_user(app, client, monkeypatch):
    _make_admin(client)
    user, _ = db.create_user("supporttarget@test.local", "hash", "Пользователь")
    assert user is not None
    ticket_id = db.create_ticket(int(user["id"]), "Вопрос", "Помогите")
    assert ticket_id

    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(
        notifications,
        "notify_support_reply",
        lambda ticket, body: calls.append((int(ticket["id"]), body)),
    )
    response = client.post(
        f"/admin/tickets/{ticket_id}/reply",
        data={"body": "Проверьте настройки приложения"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert calls and calls[0][0] == ticket_id
    assert db.get_ticket(ticket_id)["status"] == "answered"


def test_admin_new_ticket_message_contains_details(app, monkeypatch):
    admin = _make_admin(app.test_client())
    assert admin["telegram_id"] == 700001
    captured: list[str] = []
    monkeypatch.setattr(notifications, "notify_async", lambda text: captured.append(text))
    ticket = {
        "id": 42,
        "user_id": 7,
        "user_username": "user7",
        "subject": "Проблема <b>",
        "user_email": "user7@test.local",
    }
    notifications.notify_support_new(ticket, "Не работает <скрипт>")
    assert captured
    text = captured[0]
    assert "Новое обращение" in text
    assert "user7" in text
    assert "Проблема &lt;b&gt;" in text
    assert "Не работает &lt;скрипт&gt;" in text
    assert "/admin/tickets/42" in text


def test_user_reply_notification_falls_back_to_email(app, monkeypatch):
    user, _ = db.create_user("supportmail@test.local", "hash", "Почта")
    assert user is not None
    ticket = {"id": 5, "user_id": int(user["id"]), "subject": "Тема", "user_email": user["email"]}
    sent: list[tuple] = []
    monkeypatch.setattr(email_service, "send_support_reply", lambda *args: sent.append(args) or True)
    monkeypatch.setattr(notifications, "_post", lambda *args: False)
    notifications._send_support_reply(ticket, "Ответ")
    assert sent
    assert sent[0][0] == "supportmail@test.local"
    assert "/account/support/5" in sent[0][3]


def test_user_reply_notification_prefers_telegram(app, monkeypatch):
    user, _ = db.create_user("supporttg@test.local", "hash", "Телеграм")
    assert user is not None
    db.update_user(int(user["id"]), telegram_id=123456)
    ticket = {"id": 6, "user_id": int(user["id"]), "subject": "Тема"}
    posts: list[tuple] = []
    monkeypatch.setattr(notifications, "_post", lambda chat_id, text: posts.append((chat_id, text)) or True)
    monkeypatch.setattr(email_service, "send_support_reply", lambda *args: (_ for _ in ()).throw(AssertionError("email should not be used")))
    notifications._send_support_reply(ticket, "Ответ")
    assert posts and posts[0][0] == "123456"
    assert "/account/support/6" in posts[0][1]
