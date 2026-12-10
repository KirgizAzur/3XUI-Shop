from __future__ import annotations

from shopweb.utils import build_subscription_url, fmt_money, plural, safe_next


def test_money_format():
    assert fmt_money(1490).startswith("1 490")
    assert fmt_money(1490.5).startswith("1 490,50")
    assert fmt_money(0) == "0 ₽"


def test_plural():
    assert plural(1, "день", "дня", "дней") == "день"
    assert plural(2, "день", "дня", "дней") == "дня"
    assert plural(5, "день", "дня", "дней") == "дней"
    assert plural(11, "день", "дня", "дней") == "дней"


def test_safe_next_blocks_open_redirects():
    assert safe_next("/account") == "/account"
    assert safe_next("https://evil.example") == "/account"
    assert safe_next("//evil.example") == "/account"
    assert safe_next("/\\evil.example") == "/account"


def test_subscription_url_variants():
    host = {"subscription_base": "https://sub.example.com/sub/{token}", "panel_url": "https://panel:2053"}
    assert build_subscription_url(host, "abc") == "https://sub.example.com/sub/abc"

    host = {"subscription_base": "https://sub.example.com/sub", "panel_url": ""}
    assert build_subscription_url(host, "abc") == "https://sub.example.com/sub/abc"

    host = {"subscription_base": "", "panel_url": "https://panel.example.com:2053"}
    assert build_subscription_url(host, "abc") == "https://panel.example.com:2053/sub/abc"

    host = {"subscription_base": "https://sub.example.com/{uuid}", "panel_url": ""}
    assert build_subscription_url(host, "", "uuid-1") == "https://sub.example.com/uuid-1"
