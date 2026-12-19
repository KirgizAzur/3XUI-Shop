"""Расширенное подключение: страны и протоколы inbound'ов подписки.

Страна определяется по флагу в remark inbound'а (например «⚡VLESS 🇩🇪»),
протокол — по полю protocol из 3x-ui. Админ может переопределить страну,
порядок и видимость inbound'а в карточке сервера.
"""

from __future__ import annotations

import base64
import re
import time
from collections import defaultdict
from typing import Any
from urllib.parse import unquote, urlparse, urlunparse

import requests

from . import config, db, xui
from .utils import build_subscription_url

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
SUBSCRIPTION_USER_AGENT = "v2rayNG/1.8.0"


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


def _cache_holder(namespace: str = "shop_host_inbounds") -> dict[str, Any] | None:
    try:
        from flask import current_app, has_app_context

        if has_app_context():
            return current_app.extensions.setdefault(namespace, {})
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


def _config_protocol(scheme: str) -> str:
    scheme = (scheme or "").strip().lower()
    if scheme in {"hysteria2", "hy2"}:
        return "hysteria"
    if scheme in {"ss", "shadowsocks"}:
        return "shadowsocks"
    if scheme in {"wg", "wireguard"}:
        return "wireguard"
    return scheme


def parse_subscription_configs(text: str | None) -> list[dict[str, Any]]:
    """Разбирает ответ подписки (plain или base64) на отдельные конфигурации."""
    raw = (text or "").strip()
    if not raw:
        return []
    if "://" not in raw:
        compact = "".join(raw.split())
        try:
            raw = base64.b64decode(compact + "=" * (-len(compact) % 4)).decode(
                "utf-8", "replace"
            )
        except Exception:
            return []
    configs: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if "://" not in line or line.startswith(("{", "[")):
            continue
        scheme = line.split("://", 1)[0].strip().lower()
        after_scheme = line.split("://", 1)[1]
        authority = (
            after_scheme.split("#", 1)[0].split("?", 1)[0].split("/", 1)[0]
        )
        host_port = authority.rsplit("@", 1)[-1]
        host = host_port
        port: int | None = None
        if host_port.startswith("["):
            closing = host_port.find("]")
            if closing > 0:
                host = host_port[1:closing]
                rest = host_port[closing + 1 :]
                if rest.startswith(":") and rest[1:].isdigit():
                    port = int(rest[1:])
        elif ":" in host_port:
            host_part, port_part = host_port.rsplit(":", 1)
            host = host_part
            if port_part.isdigit():
                port = int(port_part)
        remark = unquote(line.rsplit("#", 1)[1]) if "#" in line else ""
        configs.append(
            {
                "uri": line,
                "scheme": scheme,
                "protocol": _config_protocol(scheme),
                "host": host,
                "port": port,
                "remark": remark,
                "country_code": flag_to_code(remark),
            }
        )
    return configs


def _download_subscription(url: str, host: dict[str, Any]) -> str:
    """Скачивает подписку. Если контейнер не может достучаться до домена подписки
    (DNS указывает на внутренний адрес), пробует тот же путь через публичный домен
    кабинета с исходным Host/SNI подписки."""
    if not url:
        return ""
    parsed = urlparse(url)
    headers = {"User-Agent": SUBSCRIPTION_USER_AGENT}
    verify = bool(int(host.get("verify_tls") or 0))
    try:
        response = requests.get(
            url, headers=headers, timeout=8, verify=verify, allow_redirects=False
        )
        if response.status_code == 200 and response.text.strip():
            return response.text
    except requests.RequestException:
        pass
    public = urlparse(config.PUBLIC_URL or "")
    if public.hostname and (
        public.hostname != parsed.hostname or public.port != parsed.port
    ):
        fallback_url = urlunparse(parsed._replace(netloc=public.netloc))
        try:
            response = requests.get(
                fallback_url,
                headers={**headers, "Host": parsed.netloc},
                timeout=8,
                verify=verify,
                allow_redirects=False,
            )
            if response.status_code == 200 and response.text.strip():
                return response.text
        except requests.RequestException:
            pass
    return ""


def get_subscription_configs(
    host: dict[str, Any] | None, key: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Конфигурации конкретных протоколов/стран из ссылки подписки ключа."""
    if not host or not key:
        return []
    host_id = int(host.get("id") or 0)
    key_id = int(key.get("id") or 0)
    cache_key = (
        host_id,
        key_id,
        str(host.get("subscription_base") or ""),
    )
    holder = _cache_holder("shop_subscription_configs")
    now = time.monotonic()
    if holder is not None:
        cached = holder.get(cache_key)
        if cached and now - float(cached[0]) < CACHE_TTL_SECONDS:
            return [dict(item) for item in cached[1]]
    url = build_subscription_url(
        host, key.get("sub_token") or "", key.get("client_uuid") or ""
    )
    try:
        text = _download_subscription(url, host)
        configs = parse_subscription_configs(text)
    except Exception:
        configs = []
    if holder is not None and configs:
        holder[cache_key] = (now, configs)
    return [dict(item) for item in configs]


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


def build_extended(
    host: dict[str, Any],
    raw_inbounds: list[dict[str, Any]],
    configs: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Собирает страны → протоколы → данные для страницы подписки."""
    if not host:
        return None
    host_id = int(host.get("id") or 0)
    meta = db.get_host_inbound_meta(host_id)
    ordered_inbounds = _ordered_host_inbounds(host, raw_inbounds)
    subscription_configs = list(configs or [])
    used_configs: set[int] = set()

    def take_config(protocol: str, port: Any, country_code: str) -> dict[str, Any] | None:
        try:
            port_number = int(port) if port is not None else None
        except (TypeError, ValueError):
            port_number = None
        candidates = [
            (index, item)
            for index, item in enumerate(subscription_configs)
            if index not in used_configs and item.get("protocol") == protocol
        ]
        if not candidates:
            return None
        if port_number is not None:
            exact = [
                pair
                for pair in candidates
                if pair[1].get("port") == port_number or pair[1].get("port") is None
            ]
            if exact:
                candidates = exact
        if country_code:
            by_country = [
                pair
                for pair in candidates
                if pair[1].get("country_code") == country_code
            ]
            if by_country:
                candidates = by_country
        index, chosen = candidates[0]
        used_configs.add(index)
        return chosen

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
        matched_config = take_config(protocol, inbound.get("port"), code)
        endpoint = _inbound_endpoint(host, inbound)
        if matched_config and matched_config.get("host"):
            config_port = matched_config.get("port") or inbound.get("port")
            endpoint = (
                f"{matched_config['host']}:{config_port}"
                if config_port
                else matched_config["host"]
            )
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
                "endpoint": endpoint,
                "config": matched_config.get("uri", "") if matched_config else "",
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
                "config": row["config"],
                "inbound_id": row["inbound_id"] if row["config"] else 0,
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
    configs = get_subscription_configs(host, key) if key else []
    try:
        return build_extended(host, raw_inbounds, configs)
    except Exception:
        return None


def config_for_inbound(
    host: dict[str, Any] | None,
    key: dict[str, Any] | None,
    inbound_id: int,
) -> dict[str, Any] | None:
    """Возвращает конкретную конфигурацию (URI) для QR-кода протокола/страны."""
    if not host or not key:
        return None
    try:
        raw_inbounds = get_host_inbounds(host)
        configs = get_subscription_configs(host, key)
        data = build_extended(host, raw_inbounds, configs)
    except Exception:
        return None
    if not data:
        return None
    for country in data.get("countries") or []:
        for proto in country.get("protocols") or []:
            if (
                int(proto.get("inbound_id") or 0) == int(inbound_id)
                and proto.get("config")
            ):
                return {
                    "uri": proto["config"],
                    "protocol": proto.get("key") or "",
                    "label": proto.get("label") or "",
                    "country_name": country.get("name") or "",
                }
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
