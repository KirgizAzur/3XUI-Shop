from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from conftest import register

from shopweb import db


def test_subscription_card_shows_plan_and_code(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "identity@test.local")
    user = db.get_user_by_email("identity@test.local")
    assert user is not None
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    db.create_key(
        user_id=int(user["id"]),
        host_id=host_id,
        client_uuid="identity-uuid",
        sub_token="identity-token",
        email="identity@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )
    page = client.get("/account/subscriptions").get_data(as_text=True)
    assert "1 месяц" in page
    assert "KZ-" in page
    assert "Тариф: 1 месяц" in page


def test_subscription_copy_icon_and_animated_qr_toggle(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "qrtoggle@test.local")
    user = db.get_user_by_email("qrtoggle@test.local")
    assert user is not None
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    key_id = db.create_key(
        user_id=int(user["id"]),
        host_id=host_id,
        client_uuid="qrtoggle-uuid",
        sub_token="qrtoggle-token",
        email="qrtoggle@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )

    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert 'class="copy-row big copy-row-link"' in page
    assert 'data-copy-icon-only' in page
    copy_button = re.search(
        r'<button[^>]*data-copy-icon-only[^>]*>(.*?)</button>', page, re.S
    )
    assert copy_button is not None
    assert "<svg" in copy_button.group(1)
    assert "Копировать" not in copy_button.group(1)
    assert 'data-qr-toggle' in page
    assert 'aria-controls="subscription-qr-card"' in page
    assert 'aria-expanded="false"' in page
    assert 'id="subscription-qr-card"' in page
    assert 'class="qr-collapse"' in page
    assert 'aria-hidden="true" inert' in page
    assert page.index("data-qr-toggle") < page.index('id="subscription-qr-card"')
    assert "QR-код для быстрого подключения" in page

    js = client.get("/static/js/app.js").get_data(as_text=True)
    assert "function initSubscriptionQr()" in js
    assert "initSubscriptionQr();" in js
    assert "data-copy-icon-only" in js
    css = client.get("/static/css/app.css").get_data(as_text=True)
    assert ".qr-collapse {" in css
    assert ".qr-collapse.is-open {" in css
    assert ".qr-toggle-btn.is-active" in css


def test_subscription_howto_section_can_collapse(app, client, host_with_plan):
    host_id, plan_id = host_with_plan
    register(client, "sectiontoggle@test.local")
    user = db.get_user_by_email("sectiontoggle@test.local")
    assert user is not None
    expiry = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    key_id = db.create_key(
        user_id=int(user["id"]),
        host_id=host_id,
        client_uuid="sectiontoggle-uuid",
        sub_token="sectiontoggle-token",
        email="sectiontoggle@test.local",
        expiry_at=expiry,
        plan_id=plan_id,
    )
    page = client.get(f"/account/subscriptions/{key_id}").get_data(as_text=True)
    assert 'class="card subscription-section" data-sub-section' in page
    assert 'data-section-toggle aria-expanded="false" aria-controls="subscription-guide-body"' in page
    assert 'id="subscription-guide-body" data-section-body aria-hidden="true" inert' in page
    assert "subscription-section is-open" not in page
    assert "Как подключиться" in page

    js = client.get("/static/js/app.js").get_data(as_text=True)
    assert "function initSubscriptionSections()" in js
    assert "initSubscriptionSections();" in js
    css = client.get("/static/css/app.css").get_data(as_text=True)
    assert ".subscription-section.is-open .sub-section-body" in css
    assert ".sub-section-body {" in css
