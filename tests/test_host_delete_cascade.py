from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def test_host_delete_removes_panel_clients_and_subscriptions(
    app, client, monkeypatch, host_with_plan
):
    host_id, plan_id = host_with_plan
    register(client, "host-delete@test.local")
    owner = db.get_user_by_email("host-delete@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    target, _ = db.create_user(
        "host-target@test.local", "unused-hash", name="Target", username="host_target"
    )
    key_id = db.create_key(
        user_id=int(target["id"]),
        host_id=host_id,
        client_uuid="host-delete-uuid",
        sub_token="host-delete-token",
        email="host-delete-key@test.local",
        expiry_at=(datetime.now(timezone.utc) + timedelta(days=30)).isoformat(
            timespec="seconds"
        ),
        plan_id=plan_id,
    )
    removed = []
    monkeypatch.setattr(
        "shopweb.xui.delete_client",
        lambda host, email, uuid="": removed.append(email) or True,
    )
    response = client.post(
        f"/admin/hosts/{host_id}/delete",
        data={"confirm": "yes"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert removed == ["host-delete-key@test.local"]
    assert db.get_host(host_id) is None
    assert db.get_plan(plan_id) is None
    assert db.get_key(key_id) is None
