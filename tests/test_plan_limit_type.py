from __future__ import annotations

from conftest import register

from shopweb import db, xui


def test_client_payload_supports_hwid_and_ip_limits():
    common = dict(
        email="user@test.local",
        client_uuid="uuid",
        sub_token="token",
        expiry_ms=1893456000000,
        flow="",
    )
    hwid = xui._client_payload(
        **common, device_limit=3, device_limit_type="hwid"
    )
    assert hwid["limitHwid"] == 3
    assert hwid["limitIp"] == 0

    ip = xui._client_payload(
        **common, device_limit=3, device_limit_type="ip"
    )
    assert ip["limitHwid"] == 0
    assert ip["limitIp"] == 3


def test_admin_can_create_hwid_limited_plan(app, client, host_with_plan):
    host_id, _ = host_with_plan
    register(client, "planlimit@test.local")
    owner = db.get_user_by_email("planlimit@test.local")
    assert owner is not None
    db.update_user(int(owner["id"]), is_admin=1)
    response = client.post(
        "/admin/plans",
        data={
            "host_id": host_id,
            "name": "HWID тариф",
            "duration_value": 1,
            "duration_unit": "month",
            "price": 199,
            "device_limit": 3,
            "device_limit_type": "hwid",
            "traffic_limit_gb": 100,
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    plans = db.list_plans(active_only=False)
    plan = next(item for item in plans if item["name"] == "HWID тариф")
    assert plan["device_limit"] == 3
    assert plan["device_limit_type"] == "hwid"
