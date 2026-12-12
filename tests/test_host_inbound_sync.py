from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def test_host_inbound_change_moves_existing_clients(app, client, monkeypatch, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "inbound-admin@test.local")
    owner = db.get_user_by_email("inbound-admin@test.local")
    db.update_user(int(owner["id"]), is_admin=1)
    target, _ = db.create_user(
        "inbound@test.local", "unused-hash", name="Inbound", username="inbound_user"
    )
    db.create_key(
        user_id=int(target["id"]),
        host_id=host_id,
        client_uuid="inbound-uuid",
        sub_token="inbound-token",
        email="inbound-key@test.local",
        expiry_at=(datetime.now(timezone.utc) + timedelta(days=30)).isoformat(
            timespec="seconds"
        ),
        plan_id=plan_id,
    )
    upserts = []
    attached = []
    removed = []
    monkeypatch.setattr(
        "shopweb.xui.upsert_client",
        lambda host, **kwargs: upserts.append((host["inbound_ids"], kwargs))
        or {"uuid": "inbound-uuid"},
    )
    monkeypatch.setattr(
        "shopweb.xui.attach_client_to_inbounds",
        lambda host, inbound_ids, email: attached.append(
            (sorted(inbound_ids), email)
        )
        or len(inbound_ids),
    )
    monkeypatch.setattr(
        "shopweb.xui.remove_client_from_inbounds",
        lambda host, inbound_ids, uuid, email="": removed.append(
            (sorted(inbound_ids), uuid, email)
        )
        or 1,
    )
    response = client.post(
        f"/admin/hosts/{host_id}",
        data={
            "name": "Test Host",
            "panel_url": "https://127.0.0.1:2053",
            "inbound_ids": "2, 3",
            "subscription_base": "https://sub.test/sub/{token}",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert upserts and upserts[0][0] == "2, 3"
    assert attached == [([2, 3], "inbound-key@test.local")]
    assert removed == [([1], "inbound-uuid", "inbound-key@test.local")]
    assert db.get_host(host_id)["inbound_ids"] == "2, 3"
