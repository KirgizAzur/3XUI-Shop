from __future__ import annotations

from shopweb import db, provisioning
from shopweb.views.account import _invitee_discount


def test_multilevel_referral_credits_three_levels(app):
    db.set_settings(
        {
            "referrals_enabled": "1",
            "referral_percent": "10",
            "referral_level2_percent": "5",
            "referral_level3_percent": "2",
        }
    )
    level1, _ = db.create_user("ref-l1@test.local", "hash", "L1")
    assert level1 is not None
    level2, _ = db.create_user(
        "ref-l2@test.local", "hash", "L2", referred_by_code=level1["referral_code"]
    )
    assert level2 is not None
    level3, _ = db.create_user(
        "ref-l3@test.local", "hash", "L3", referred_by_code=level2["referral_code"]
    )
    assert level3 is not None
    buyer, _ = db.create_user(
        "ref-buyer@test.local", "hash", "Buyer", referred_by_code=level3["referral_code"]
    )
    assert buyer is not None
    order = db.create_order(
        user_id=int(buyer["id"]),
        kind="purchase",
        amount=100,
        discount=0,
        total=100,
        status="completed",
        payment_method="manual",
    )
    provisioning._credit_referral(order)

    assert round(float(db.get_user(int(level3["id"]))["balance"]), 2) == 10.0
    assert round(float(db.get_user(int(level2["id"]))["balance"]), 2) == 5.0
    assert round(float(db.get_user(int(level1["id"]))["balance"]), 2) == 2.0


def test_invitee_discount_only_for_first_purchase(app):
    db.set_settings(
        {
            "referrals_enabled": "1",
            "referral_invitee_discount_enabled": "1",
            "referral_invitee_discount_percent": "10",
        }
    )
    referrer, _ = db.create_user("ref-owner@test.local", "hash", "Owner")
    assert referrer is not None
    invited, _ = db.create_user(
        "ref-invited@test.local",
        "hash",
        "Invited",
        referred_by_code=referrer["referral_code"],
    )
    assert invited is not None

    percent, amount = _invitee_discount(invited, 200)
    assert percent == 10.0
    assert amount == 20.0

    db.create_order(
        user_id=int(invited["id"]),
        kind="purchase",
        amount=100,
        discount=0,
        total=100,
        status="completed",
        payment_method="manual",
    )
    assert _invitee_discount(invited, 200) == (0.0, 0.0)
