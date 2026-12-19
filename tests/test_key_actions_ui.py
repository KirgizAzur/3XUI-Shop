from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db, xui


def _admin_and_key(client, host_id: int, plan_id: int):
    register(client, "keysuiadmin@test.local")
    admin = db.get_user_by_email("keysuiadmin@test.local")
    assert admin is not None
    db.update_user(int(admin["id"]), is_admin=1)
    owner, _ = db.create_user("keysuiowner@test.local", "hash", "Владелец")
    assert owner is not None
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    key_id = db.create_key(
        int(owner["id"]),
        host_id,
        "keys-ui-uuid",
        "keys-ui-token",
        "keysuiowner@test.local",
        expiry,
        device_limit=2,
        device_limit_type="ip",
        plan_id=plan_id,
    )
    return int(owner["id"]), key_id


def test_keys_page_and_user_detail_show_edit_and_open_icons(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    owner_id, key_id = _admin_and_key(client, host_id, plan_id)

    keys_page = client.get("/admin/keys")
    assert keys_page.status_code == 200
    keys_html = keys_page.get_data(as_text=True)
    assert 'class="key-actions"' in keys_html
    assert 'title="Редактировать"' in keys_html
    assert 'title="Открыть"' in keys_html
    assert 'data-confirm="Удалить подписку и клиента в панели?"' in keys_html
    # В меню редактирования есть действия, но нет пункта «Открыть».
    pop = keys_html.split("row-actions-pop", 1)[1].split("</details>", 1)[0]
    assert "Задать срок" in pop and "Задать трафик" in pop and "Сменить лимит" in pop
    assert "Открыть" not in pop
    assert f"/admin/keys/{key_id}/expiry" in pop

    user_page = client.get(f"/admin/users/{owner_id}")
    assert user_page.status_code == 200
    user_html = user_page.get_data(as_text=True)
    assert 'class="key-actions"' in user_html
    assert 'title="Редактировать"' in user_html
    assert 'title="Открыть"' in user_html
    assert f'href="/account/subscriptions/{key_id}"' in user_html
    pop = user_html.split("row-actions-pop", 1)[1].split("</details>", 1)[0]
    assert "Открыть" not in pop
    assert "Задать срок" in pop and "Удалить" in pop


def test_key_edit_actions_return_to_originating_page(app, client, host_with_plan, monkeypatch):
    host_id, plan_id = host_with_plan
    owner_id, key_id = _admin_and_key(client, host_id, plan_id)
    monkeypatch.setattr(xui, "upsert_client", lambda *args, **kwargs: {})

    response = client.post(
        f"/admin/keys/{key_id}/limit-type",
        data={"device_limit_type": "hwid", "next": f"/admin/users/{owner_id}"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/admin/users/{owner_id}")
    assert db.get_key(key_id)["device_limit_type"] == "hwid"

    response = client.post(
        f"/admin/keys/{key_id}/limit-type",
        data={"device_limit_type": "ip", "next": "/admin/keys?q=keysuiowner"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/keys?q=keysuiowner")

    # Внешний next отклоняется — возвращаемся в список подписок.
    response = client.post(
        f"/admin/keys/{key_id}/limit-type",
        data={"device_limit_type": "hwid", "next": "https://evil.example/phish"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/keys")
