from __future__ import annotations

import time

from shopweb import notifications

TELEGRAM_ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 15; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.8154.107 Mobile Safari/537.36 "
    "Telegram-Android/13.1.1 (Xiaomi 23021RAA2Y; Android 15; SDK 35; HIGH)"
)
EDGE_WINDOWS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0"
)
YANDEX_IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "YaBrowser/26.12.1.2314.10 YaApp_iOS/2612.1 YaApp_iOS_Browser/2612.1 "
    "Safari/604.1 SA/3 Version/27.2"
)
SAFARI_IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
CHROME_ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)


def test_login_device_labels_for_telegram_and_browsers():
    assert (
        notifications._login_device_label(TELEGRAM_ANDROID_UA, "telegram_mini_app")
        == "Telegram (Android 15)"
    )
    assert (
        notifications._login_device_label(EDGE_WINDOWS_UA, "telegram_mini_app")
        == "Telegram (Windows)"
    )
    assert notifications._login_device_label(EDGE_WINDOWS_UA) == "Microsoft Edge (Windows)"
    assert notifications._login_device_label(YANDEX_IOS_UA) == "Yandex Browser (iOS 18.7)"
    assert notifications._login_device_label(SAFARI_IOS_UA) == "Safari (iOS 18.7)"
    assert notifications._login_device_label(CHROME_ANDROID_UA) == "Chrome (Android 14)"
    assert notifications._login_device_label("") == "Неизвестное устройство"


def test_login_ip_label_marks_local_gateway_and_keeps_public_ip():
    assert (
        notifications._login_ip_label("172.18.0.1")
        == "172.18.0.1 (локальный шлюз / VPN)"
    )
    assert notifications._login_ip_label("80.89.194.239") == "80.89.194.239"
    assert notifications._login_ip_label("") == "—"


def test_login_notification_uses_human_readable_fields(app, monkeypatch):
    captured: list[tuple[str, str]] = []
    monkeypatch.setattr(
        notifications,
        "_post",
        lambda chat_id, text: captured.append((chat_id, text)) or True,
    )
    monkeypatch.setattr(
        notifications.db,
        "get_setting",
        lambda key, default=None: "Europe/Moscow" if key == "timezone" else default,
    )
    notifications.notify_login(
        {"username": "KirgizAzur", "telegram_id": "123456"},
        "172.18.0.1",
        TELEGRAM_ANDROID_UA,
        device_hint="telegram_mini_app",
    )
    for _ in range(50):
        if captured:
            break
        time.sleep(0.02)
    assert captured
    text = captured[0][1]
    assert "Вход в аккаунт" in text
    assert "IP: <code>172.18.0.1 (локальный шлюз / VPN)</code>" in text
    assert "Приложение / браузер: Telegram (Android 15)" in text
    assert "Устройство:" not in text
