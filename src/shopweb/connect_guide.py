"""Контент страницы «Как подключиться»: устройства, приложения и инструкция."""

from __future__ import annotations

import json
from urllib.parse import quote, urlsplit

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

# Плейсхолдеры: {url} — ссылка подписки как есть, {url_encoded} — URL-кодированная,
# {name} / {name_encoded} — название приложения.
DEFAULT_DEEPLINKS = {
    "happ": "happ://add/{url}",
    "incy": "incy://import/{url}",
    "karing": "karing://install-config?url={url_encoded}&name={name_encoded}",
}
_BLOCKED_SCHEMES = {"javascript", "data", "vbscript", "file"}


def clean_url(value: str) -> str:
    """Оставляем только безопасные http(s)-ссылки для скачивания."""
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


def default_deeplink(name: str) -> str:
    """Стандартная схема открытия для известных приложений."""
    key = (name or "").strip().lower()
    return DEFAULT_DEEPLINKS.get(key, "")


def clean_deeplink(value: str) -> str:
    """Проверяет схему deep link и плейсхолдеры; опасные схемы отбрасывает."""
    raw = (value or "").strip()[:MAX_URL_LENGTH]
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    scheme = (parsed.scheme or "").lower()
    if not scheme or scheme in _BLOCKED_SCHEMES or "://" not in raw:
        return ""
    return raw


def build_deeplink(template: str, subscription_url: str, app_name: str = "") -> str:
    """Подставляет ссылку подписки в шаблон deep link."""
    if not template or not subscription_url:
        return ""
    if "{url}" not in template and "{url_encoded}" not in template:
        return ""
    return (
        template.replace("{url_encoded}", quote(subscription_url, safe=""))
        .replace("{url}", subscription_url)
        .replace("{name_encoded}", quote(app_name or "", safe=""))
        .replace("{name}", app_name or "")
    )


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


def _normalize_app(item: object, index: int) -> dict:
    raw = item if isinstance(item, dict) else {}
    name = str(raw.get("name") or "").strip()[:MAX_NAME_LENGTH]
    deeplink = clean_deeplink(str(raw.get("deeplink") or ""))
    if not deeplink and name:
        deeplink = default_deeplink(name)
    return {
        "name": name,
        "deeplink": deeplink,
    }


def _parse_json_list(raw: str) -> tuple[list, bool]:
    if not raw:
        return [], False
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return [], False
    if isinstance(data, dict):
        data = data.get("apps") or data.get("devices") or []
    if not isinstance(data, list):
        return [], False
    return data, True


def load_apps(raw_apps: str, raw_devices: str = "", *, pad: bool = False) -> list[dict]:
    """Читает общий список приложений. Если его ещё нет — берёт из старых настроек."""
    data, configured = _parse_json_list(raw_apps)
    if configured:
        apps = [
            _normalize_app(item, index)
            for index, item in enumerate(data[:MAX_APPS])
        ]
    else:
        apps = []
        devices = load_devices(raw_devices)
        for index in range(MAX_APPS):
            name = ""
            for device in devices:
                if index < len(device["apps"]) and device["apps"][index]["name"]:
                    name = device["apps"][index]["name"]
                    break
            if name:
                apps.append({"name": name, "deeplink": default_deeplink(name)})
    if pad:
        while len(apps) < MAX_APPS:
            apps.append({"name": "", "deeplink": ""})
    return apps[:MAX_APPS]


def apps_from_form(form) -> tuple[list[dict], list[str]]:
    """Разбирает общие 4 приложения из формы админки."""
    apps: list[dict] = []
    warnings: list[str] = []
    has_global_fields = any(
        f"connect_app_{index}_name" in form for index in range(1, MAX_APPS + 1)
    )
    legacy_names: list[str] = []
    for index in range(1, MAX_APPS + 1):
        legacy = ""
        for device_index in range(1, MAX_DEVICES + 1):
            legacy = (
                form.get(f"connect_device_{device_index}_app_{index}_name") or ""
            ).strip()[:MAX_NAME_LENGTH]
            if legacy:
                break
        legacy_names.append(legacy)
    for index in range(1, MAX_APPS + 1):
        if has_global_fields:
            name = (form.get(f"connect_app_{index}_name") or "").strip()[
                :MAX_NAME_LENGTH
            ]
            raw_deeplink = (form.get(f"connect_app_{index}_deeplink") or "").strip()
        else:
            name = legacy_names[index - 1]
            raw_deeplink = ""
        deeplink = clean_deeplink(raw_deeplink) or default_deeplink(name)
        if raw_deeplink and not deeplink:
            warnings.append(
                f"Deep link для «{name or f'приложения {index}'}» должен начинаться со схемы вида app://"
            )
        if name and not deeplink:
            warnings.append(
                f"У приложения «{name}» не указан deep link — кнопка под ссылкой не появится"
            )
        apps.append({"name": name, "deeplink": deeplink})
    return apps, warnings


def dump_apps(apps: list[dict]) -> str:
    return json.dumps(apps[:MAX_APPS], ensure_ascii=False, separators=(",", ":"))


def load_devices(
    raw: str, *, apps: list[dict] | None = None, pad_apps: bool = False
) -> list[dict]:
    """Читает устройства и (если передан apps) синхронизирует названия приложений."""
    data, _ = _parse_json_list(raw)
    devices = [
        _normalize_device(item, index)
        for index, item in enumerate(data[:MAX_DEVICES])
    ]
    while len(devices) < MAX_DEVICES:
        index = len(devices)
        devices.append({"name": DEVICE_DEFAULTS[index], "apps": []})
    if apps is not None:
        for device in devices:
            aligned: list[dict] = []
            for index in range(MAX_APPS):
                app = apps[index] if index < len(apps) else {}
                name = str(app.get("name") or "").strip()[:MAX_NAME_LENGTH]
                existing = next(
                    (item for item in device["apps"] if item["name"] == name),
                    None,
                )
                if existing is None and index < len(device["apps"]):
                    existing = device["apps"][index]
                if not name:
                    if pad_apps:
                        aligned.append({"name": "", "url": "", "instruction": ""})
                    continue
                aligned.append(
                    {
                        "name": name,
                        "url": existing["url"] if existing else "",
                        "instruction": existing["instruction"] if existing else "",
                    }
                )
            device["apps"] = aligned[:MAX_APPS]
        if pad_apps:
            for device in devices:
                while len(device["apps"]) < MAX_APPS:
                    device["apps"].append({"name": "", "url": "", "instruction": ""})
    elif pad_apps:
        for device in devices:
            device["apps"] = device["apps"][:MAX_APPS] + [
                {"name": "", "url": "", "instruction": ""}
                for _ in range(MAX_APPS - len(device["apps"]))
            ]
    return devices


def public_apps(raw_apps: str, raw_devices: str = "") -> list[dict]:
    """Список приложений для кнопок под ссылкой подписки."""
    return [
        app
        for app in load_apps(raw_apps, raw_devices)
        if app["name"] and app["deeplink"]
    ]


def public_devices(raw: str, raw_apps: str = "") -> list[dict]:
    """Устройства и приложения для публичной страницы «Как подключиться»."""
    apps = load_apps(raw_apps, raw)
    devices = load_devices(raw, apps=apps)
    return [device for device in devices if device["apps"]]


def devices_from_form(form, apps: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """Разбирает устройства: названия приложений берутся из общего списка apps."""
    devices: list[dict] = []
    warnings: list[str] = []
    for index in range(1, MAX_DEVICES + 1):
        name = (form.get(f"connect_device_{index}_name") or "").strip()[
            :MAX_DEVICE_NAME_LENGTH
        ]
        device_apps: list[dict] = []
        for app_index in range(1, MAX_APPS + 1):
            if apps is not None and app_index <= len(apps):
                app_name = str(apps[app_index - 1].get("name") or "").strip()[
                    :MAX_NAME_LENGTH
                ]
            else:
                app_name = (
                    form.get(f"connect_device_{index}_app_{app_index}_name") or ""
                ).strip()[:MAX_NAME_LENGTH]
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
            device_apps.append(
                {
                    "name": app_name or f"Приложение {len(device_apps) + 1}",
                    "url": url,
                    "instruction": instruction,
                }
            )
        devices.append(
            {
                "name": name or DEVICE_DEFAULTS[index - 1],
                "apps": device_apps,
            }
        )
    return devices, warnings


def dump_devices(devices: list[dict]) -> str:
    return json.dumps(devices, ensure_ascii=False, separators=(",", ":"))
