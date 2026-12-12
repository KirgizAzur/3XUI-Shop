"""Контент страницы «Как подключиться»: устройства, приложения и инструкция."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

DEVICE_DEFAULTS = (
    "Android",
    "iPhone | iPad | macOS",
    "Windows",
    "Linux",
    "Android TV",
    "Apple TV",
)
LEGACY_DEVICE_DEFAULTS = (
    "Android",
    "iPhone / iPad",
    "Windows",
    "macOS",
    "Android TV",
    "Apple TV",
)
MAX_DEVICES = len(DEVICE_DEFAULTS)
MAX_APPS = 4
MAX_NAME_LENGTH = 80
MAX_DEVICE_NAME_LENGTH = 40
MAX_INSTRUCTION_LENGTH = 2000
MAX_URL_LENGTH = 500


def clean_url(value: str) -> str:
    """Оставляем только безопасные http(s)-ссылки."""
    url = (value or "").strip()[:MAX_URL_LENGTH]
    if not url:
        return ""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return url


def _normalize_device(item: object, index: int) -> dict:
    raw = item if isinstance(item, dict) else {}
    name = str(raw.get("name") or "").strip()[:MAX_DEVICE_NAME_LENGTH]
    if not name or (
        index < len(LEGACY_DEVICE_DEFAULTS)
        and name == LEGACY_DEVICE_DEFAULTS[index]
    ):
        name = DEVICE_DEFAULTS[index]
    apps_raw = raw.get("apps")
    if not isinstance(apps_raw, list):
        apps_raw = []
    apps = []
    for app in apps_raw[:MAX_APPS]:
        if not isinstance(app, dict):
            continue
        app_name = str(app.get("name") or "").strip()[:MAX_NAME_LENGTH]
        url = clean_url(str(app.get("url") or ""))
        instruction = str(app.get("instruction") or "").strip()[
            :MAX_INSTRUCTION_LENGTH
        ]
        if not app_name and not url and not instruction:
            continue
        apps.append(
            {
                "name": app_name or f"Приложение {len(apps) + 1}",
                "url": url,
                "instruction": instruction,
            }
        )
    return {
        "name": name,
        "apps": apps,
    }


def load_devices(raw: str, *, pad_apps: bool = False) -> list[dict]:
    """Читает JSON из настроек; всегда возвращает четыре устройства."""
    try:
        data = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        data = []
    if isinstance(data, dict):
        data = data.get("devices") or []
    if not isinstance(data, list):
        data = []
    devices = [
        _normalize_device(item, index)
        for index, item in enumerate(data[:MAX_DEVICES])
    ]
    while len(devices) < MAX_DEVICES:
        index = len(devices)
        devices.append({"name": DEVICE_DEFAULTS[index], "apps": []})
    if pad_apps:
        for device in devices:
            device["apps"] = device["apps"][:MAX_APPS] + [
                {"name": "", "url": "", "instruction": ""}
                for _ in range(MAX_APPS - len(device["apps"]))
            ]
    return devices


def public_devices(raw: str) -> list[dict]:
    """Только устройства, у которых заполнено хотя бы одно приложение."""
    return [device for device in load_devices(raw) if device["apps"]]


def devices_from_form(form) -> tuple[list[dict], list[str]]:
    """Разбирает поля админки: 6 устройств × 4 приложения."""
    devices: list[dict] = []
    warnings: list[str] = []
    for index in range(1, MAX_DEVICES + 1):
        name = (form.get(f"connect_device_{index}_name") or "").strip()[
            :MAX_DEVICE_NAME_LENGTH
        ]
        apps: list[dict] = []
        for app_index in range(1, MAX_APPS + 1):
            app_name = (form.get(f"connect_device_{index}_app_{app_index}_name") or "").strip()[
                :MAX_NAME_LENGTH
            ]
            raw_url = (
                form.get(f"connect_device_{index}_app_{app_index}_url") or ""
            ).strip()
            instruction = (
                form.get(f"connect_device_{index}_app_{app_index}_instruction") or ""
            ).strip()[:MAX_INSTRUCTION_LENGTH]
            url = clean_url(raw_url)
            if raw_url and not url:
                warnings.append(
                    f"Ссылка для «{app_name or 'приложения'}» должна начинаться с http:// или https://"
                )
            if not app_name and not url and not instruction:
                continue
            apps.append(
                {
                    "name": app_name or f"Приложение {len(apps) + 1}",
                    "url": url,
                    "instruction": instruction,
                }
            )
        devices.append(
            {
                "name": name or DEVICE_DEFAULTS[index - 1],
                "apps": apps,
            }
        )
    return devices, warnings


def dump_devices(devices: list[dict]) -> str:
    return json.dumps(devices, ensure_ascii=False, separators=(",", ":"))
