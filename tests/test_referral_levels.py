from __future__ import annotations

from shopweb import db, provisioning
from shopweb.views.account import _invitee_discount


def test_referral_tier_grows_with_invited_count(app):
    db.set_settings(
        {
            "referrals_enabled": "1",
            "referral_percent": "10",
            "referral_tier1_count": "2",
            "referral_tier1_percent": "15",
            "referral_tier2_count": "4",
            "referral_tier2_percent": "20",
            "referral_tier3_count": "6",
            "referral_tier3_percent": "25",
        }
    )
    referrer, _ = db.create_user("tier-owner@test.local", "hash", "Owner")
    assert referrer is not None
    invited = []
    for index in range(3):
        user, _ = db.create_user(
            f"tier-invited-{index}@test.local",
            "hash",
            f"Invited {index}",
            referred_by_code=referrer["referral_code"],
        )
        assert user is not None
        invited.append(user)
    buyer = invited[0]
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

    # 3 приглашённых: достигнут второй порог (4 ещё нет), уровень 1 = 15%.
    assert round(float(db.get_user(int(referrer["id"]))["balance"]), 2) == 15.0
    assert round(float(db.get_user(int(referrer["id"]))["referral_balance"]), 2) == 15.0


def test_invitee_discount_uses_referrer_tier(app):
    db.set_settings(
        {
            "referrals_enabled": "1",
            "referral_invitee_discount_enabled": "1",
            "referral_invitee_discount_percent": "5",
            "referral_invitee_tier1_count": "2",
            "referral_invitee_tier1_percent": "15",
        }
    )
    referrer, _ = db.create_user("tier-discount-owner@test.local", "hash", "Owner")
    assert referrer is not None
    invited = []
    for index in range(2):
        user, _ = db.create_user(
            f"tier-discount-{index}@test.local",
            "hash",
            f"Invited {index}",
            referred_by_code=referrer["referral_code"],
        )
        assert user is not None
        invited.append(user)
    percent, amount = _invitee_discount(invited[0], 200)
    assert percent == 15.0
    assert amount == 30.0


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
