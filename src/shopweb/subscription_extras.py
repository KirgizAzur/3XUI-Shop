"""Расширенное подключение: страны и протоколы inbound'ов подписки.

Страна определяется по флагу в remark inbound'а (например «⚡VLESS 🇩🇪»),
протокол — по полю protocol из 3x-ui. Админ может переопределить страну,
порядок и видимость inbound'а в карточке сервера.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from typing import Any
from urllib.parse import urlparse

from . import db, xui

COUNTRY_NAMES = {
    "AE": "ОАЭ",
    "AM": "Армения",
    "AT": "Австрия",
    "AU": "Австралия",
    "AZ": "Азербайджан",
    "BE": "Бельгия",
    "BG": "Болгария",
    "BR": "Бразилия",
    "BY": "Беларусь",
    "CA": "Канада",
    "CH": "Швейцария",
    "CN": "Китай",
    "CZ": "Чехия",
    "DE": "Германия",
    "DK": "Дания",
    "EE": "Эстония",
    "ES": "Испания",
    "FI": "Финляндия",
    "FR": "Франция",
    "GB": "Великобритания",
    "GE": "Грузия",
    "GR": "Греция",
    "HK": "Гонконг",
    "HU": "Венгрия",
    "IE": "Ирландия",
    "IL": "Израиль",
    "IN": "Индия",
    "IT": "Италия",
    "JP": "Япония",
    "KZ": "Казахстан",
    "KR": "Южная Корея",
    "LT": "Литва",
    "LU": "Люксембург",
    "LV": "Латвия",
    "MD": "Молдова",
    "MX": "Мексика",
    "NL": "Нидерланды",
    "NO": "Норвегия",
    "PL": "Польша",
    "PT": "Португалия",
    "RO": "Румыния",
    "RS": "Сербия",
    "RU": "Россия",
    "SE": "Швеция",
    "SG": "Сингапур",
    "SK": "Словакия",
    "TR": "Турция",
    "UA": "Украина",
    "US": "США",
    "UZ": "Узбекистан",
    "ZA": "ЮАР",
}

PROTOCOL_LABELS = {
    "vless": "VLESS",
    "vmess": "VMess",
    "trojan": "Trojan",
    "shadowsocks": "Shadowsocks",
    "hysteria": "Hysteria",
    "hysteria2": "Hysteria2",
    "tuic": "TUIC",
    "wireguard": "WireGuard",
    "mixed": "Mixed",
    "http": "HTTP",
    "mtproto": "MTProto",
    "amneziawg": "AmneziaWG",
    "tunnel": "Tunnel",
    "tun": "TUN",
    "masque": "MASQUE",
}

PROTOCOL_ICONS = {
    "vless": "globe",
    "vmess": "globe",
    "trojan": "shield",
    "shadowsocks": "shield",
    "hysteria": "zap",
    "hysteria2": "zap",
    "tuic": "zap",
    "wireguard": "shield",
    "mixed": "globe",
    "http": "globe",
    "mtproto": "send",
    "amneziawg": "shield",
}

PROTOCOL_SUBTITLES = {
    "vless": "Протокол в ссылке подписки",
    "vmess": "Протокол в ссылке подписки",
    "trojan": "Протокол в ссылке подписки",
    "shadowsocks": "Протокол в ссылке подписки",
    "hysteria": "Протокол в ссылке подписки · UDP",
    "hysteria2": "Протокол в ссылке подписки · UDP",
    "tuic": "Протокол в ссылке подписки · UDP",
}

# Протоколы, которые 3x-ui отдаёт обычной ссылкой подписки.
LINK_PROTOCOLS = {
    "vless",
    "vmess",
    "trojan",
    "shadowsocks",
    "hysteria",
    "hysteria2",
    "tuic",
}

CACHE_TTL_SECONDS = 60


def flag_to_code(value: str | None) -> str:
    """Находит первый флаг-эмодзи в строке и возвращает ISO-код (DE, NL...)."""
    chars = list(value or "")
    for index in range(len(chars) - 1):
        first, second = ord(chars[index]), ord(chars[index + 1])
        if 0x1F1E6 <= first <= 0x1F1FF and 0x1F1E6 <= second <= 0x1F1FF:
            return chr(first - 0x1F1E6 + ord("A")) + chr(second - 0x1F1E6 + ord("A"))
    return ""


def normalize_country_code(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    from_flag = flag_to_code(raw)
    if from_flag:
        return from_flag
    match = re.search(r"[A-Za-z]{2}", raw)
    return match.group(0).upper() if match else ""


def country_name(code: str | None) -> str:
    normalized = normalize_country_code(code)
    if not normalized:
        return ""
    return COUNTRY_NAMES.get(normalized, normalized)


def protocol_key(value: str | None) -> str:
    return (value or "").strip().lower()


def protocol_label(value: str | None) -> str:
    key = protocol_key(value)
    if not key:
        return ""
    if key in PROTOCOL_LABELS:
        return PROTOCOL_LABELS[key]
    return key.upper() if len(key) <= 5 else key.capitalize()


def protocol_icon(value: str | None) -> str:
    return PROTOCOL_ICONS.get(protocol_key(value), "link")


def protocol_subtitle(value: str | None) -> str:
    return PROTOCOL_SUBTITLES.get(protocol_key(value), "Протокол в ссылке подписки")


def plural_count(count: int, one: str, few: str, many: str) -> str:
    tail = abs(count) % 100
    if 11 <= tail <= 14:
        return many
    tail %= 10
    if tail == 1:
        return one
    if 2 <= tail <= 4:
        return few
    return many


def resolve_country(
    remark: str | None,
    host: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Возвращает (код страны, название) с учётом ручного переопределения."""
    host = host or {}
    meta = meta or {}
    code = normalize_country_code(meta.get("country_code") or "")
    name = (meta.get("country_name") or "").strip()
    if not code:
        code = flag_to_code(remark)
    if not code and not name and host:
        host_flag = (host.get("flag") or "").strip()
        host_code = flag_to_code(host_flag) or normalize_country_code(host_flag)
        if host_code and "," not in host_flag:
            code = host_code
        else:
            label = (host.get("server_label") or "").strip()
            if label and not any(sep in label for sep in ("·", ",", "/", "|")):
                name = label
    if code and not name:
        name = country_name(code)
    if name and not code:
        code = normalize_country_code(name)
    return code, name or code


def _cache_holder() -> dict[str, Any] | None:
    try:
        from flask import current_app, has_app_context

        if has_app_context():
            return current_app.extensions.setdefault("shop_host_inbounds", {})
    except Exception:  # pragma: no cover - вне Flask-контекста
        return None
    return None


def get_host_inbounds(host: dict[str, Any], *, force: bool = False) -> list[dict[str, Any]]:
    """Inbound'ы панели с коротким кэшем на время процесса."""
    host_id = int(host.get("id") or 0)
    cache_key = (
        host_id,
        str(host.get("panel_url") or ""),
        str(host.get("inbound_ids") or ""),
    )
    holder = _cache_holder()
    now = time.monotonic()
    if holder is not None and not force:
        cached = holder.get(cache_key)
        if cached and now - float(cached[0]) < CACHE_TTL_SECONDS:
            return [dict(item) for item in cached[1]]
    raw = xui.inbounds(host) or []
    normalized: list[dict[str, Any]] = []
    for inbound in raw:
        try:
            inbound_id = int(inbound.get("id"))
        except (TypeError, ValueError):
            continue
        normalized.append(
            {
                "id": inbound_id,
                "remark": str(inbound.get("remark") or "").strip(),
                "protocol": protocol_key(inbound.get("protocol")),
                "port": inbound.get("port"),
                "enable": bool(inbound.get("enable", True)),
            }
        )
    if holder is not None:
        holder[cache_key] = (now, normalized)
    return [dict(item) for item in normalized]


def _server_hostname(host: dict[str, Any]) -> str:
    for key in ("panel_url", "subscription_base"):
        value = str(host.get(key) or "").strip()
        if not value:
            continue
        try:
            parsed = urlparse(value)
        except ValueError:
            continue
        if parsed.hostname:
            return parsed.hostname
    return ""


def _inbound_endpoint(host: dict[str, Any], inbound: dict[str, Any]) -> str:
    server = _server_hostname(host)
    port = inbound.get("port")
    if server and port:
        return f"{server}:{port}"
    return f"{server}:{port}" if port else server


def _ordered_host_inbounds(
    host: dict[str, Any], raw_inbounds: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_id = {int(item["id"]): item for item in raw_inbounds if item.get("id") is not None}
    ordered: list[dict[str, Any]] = []
    for inbound_id in db.parse_inbound_ids(host.get("inbound_ids") or ""):
        inbound = by_id.get(inbound_id)
        if inbound and inbound.get("enable", True):
            ordered.append(inbound)
    return ordered


def build_extended(host: dict[str, Any], raw_inbounds: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Собирает страны → протоколы → данные для страницы подписки."""
    if not host:
        return None
    host_id = int(host.get("id") or 0)
    meta = db.get_host_inbound_meta(host_id)
    ordered_inbounds = _ordered_host_inbounds(host, raw_inbounds)
    rows: list[dict[str, Any]] = []
    for index, inbound in enumerate(ordered_inbounds):
        inbound_id = int(inbound["id"])
        protocol = protocol_key(inbound.get("protocol"))
        if protocol not in LINK_PROTOCOLS:
            # Mixed / MTProto / AmneziaWG подключаются отдельными блоками данных.
            continue
        inbound_meta = meta.get(inbound_id, {})
        if inbound_meta and not int(inbound_meta.get("is_visible", 1)):
            continue
        code, name = resolve_country(inbound.get("remark"), host, inbound_meta)
        if not (code or name):
            continue
        explicit_order = int(inbound_meta.get("sort_order") or 0) if inbound_meta else 0
        order = explicit_order if explicit_order > 0 else (index + 1) * 10
        rows.append(
            {
                "inbound_id": inbound_id,
                "protocol": protocol,
                "label": protocol_label(protocol),
                "icon": protocol_icon(protocol),
                "subtitle": protocol_subtitle(protocol),
                "country_key": code or name,
                "country_code": code,
                "country_name": name,
                "order": order,
                "endpoint": _inbound_endpoint(host, inbound),
            }
        )

    if not rows:
        return None

    rows.sort(key=lambda row: (row["order"], row["inbound_id"]))
    countries: dict[str, dict[str, Any]] = {}
    protocol_countries: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        country_key = row["country_key"]
        country = countries.get(country_key)
        if country is None:
            country = {
                "key": country_key,
                "code": row["country_code"],
                "name": row["country_name"],
                "protocols": [],
                "_protocols": {},
            }
            countries[country_key] = country
        proto_key = row["protocol"]
        protocol_countries[proto_key].add(country_key)
        entry = country["_protocols"].get(proto_key)
        if entry is None:
            entry = {
                "key": proto_key,
                "label": row["label"],
                "icon": row["icon"],
                "subtitle": row["subtitle"],
                "kind": "link",
                "endpoints": [],
            }
            country["_protocols"][proto_key] = entry
            country["protocols"].append(entry)
        if row["endpoint"]:
            entry["endpoints"].append(row["endpoint"])

    country_list = list(countries.values())
    all_protocol_keys: list[str] = []
    for country in country_list:
        country.pop("_protocols", None)
        for proto in country["protocols"]:
            count = len(protocol_countries.get(proto["key"], set()))
            if count <= 1:
                proto["availability"] = "1 страна"
            else:
                proto["availability"] = f"{count} {plural_count(count, 'страна', 'страны', 'стран')}"
            if proto["key"] not in all_protocol_keys:
                all_protocol_keys.append(proto["key"])

    country_count = len(country_list)
    protocol_count = len(all_protocol_keys)
    badge = (
        f"{country_count} {plural_count(country_count, 'страна', 'страны', 'стран')} · "
        f"{protocol_count} {plural_count(protocol_count, 'протокол', 'протокола', 'протоколов')}"
    )
    return {
        "countries": country_list,
        "country_count": country_count,
        "protocol_count": protocol_count,
        "badge": badge,
    }


def extended_connection(host: dict[str, Any] | None, key: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Безопасно получает расширенный блок для страницы подписки."""
    if not host:
        return None
    try:
        raw_inbounds = get_host_inbounds(host)
    except Exception:
        return None
    try:
        return build_extended(host, raw_inbounds)
    except Exception:
        return None


def admin_inbound_rows(host: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Строки для редактирования стран inbound'ов в админке."""
    host_id = int(host.get("id") or 0)
    meta = db.get_host_inbound_meta(host_id)
    error = ""
    try:
        raw_inbounds = get_host_inbounds(host, force=True)
    except Exception:
        raw_inbounds = []
        error = "Не удалось получить inbound'ы из панели. Показаны сохранённые настройки."
    rows: list[dict[str, Any]] = []
    by_id = {int(item["id"]): item for item in raw_inbounds if item.get("id") is not None}
    if raw_inbounds:
        for index, inbound_id in enumerate(db.parse_inbound_ids(host.get("inbound_ids") or "")):
            inbound = by_id.get(inbound_id)
            if not inbound:
                continue
            inbound_meta = meta.get(inbound_id, {})
            auto_code, auto_name = resolve_country(inbound.get("remark"), host, {})
            code = normalize_country_code(inbound_meta.get("country_code") or "") or auto_code
            name = (inbound_meta.get("country_name") or "").strip() or auto_name
            explicit_order = int(inbound_meta.get("sort_order") or 0) if inbound_meta else 0
            rows.append(
                {
                    "inbound_id": inbound_id,
                    "remark": inbound.get("remark") or "",
                    "protocol": protocol_key(inbound.get("protocol")),
                    "label": protocol_label(inbound.get("protocol")),
                    "port": inbound.get("port") or "",
                    "country_code": code,
                    "country_name": name,
                    "sort_order": explicit_order or (index + 1) * 10,
                    "is_visible": bool(int(inbound_meta.get("is_visible", 1))) if inbound_meta else True,
                    "link_supported": protocol_key(inbound.get("protocol")) in LINK_PROTOCOLS,
                }
            )
    else:
        for inbound_id, inbound_meta in sorted(
            meta.items(), key=lambda pair: (int(pair[1].get("sort_order") or 0), pair[0])
        ):
            rows.append(
                {
                    "inbound_id": inbound_id,
                    "remark": "",
                    "protocol": "",
                    "label": "",
                    "port": "",
                    "country_code": inbound_meta.get("country_code") or "",
                    "country_name": inbound_meta.get("country_name") or "",
                    "sort_order": int(inbound_meta.get("sort_order") or 0),
                    "is_visible": bool(int(inbound_meta.get("is_visible", 1))),
                    "link_supported": False,
                }
            )
    rows.sort(key=lambda row: (int(row.get("sort_order") or 0), int(row["inbound_id"])))
    return rows, error
