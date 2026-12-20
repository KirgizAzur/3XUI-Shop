"""Расширенное подключение: страны и протоколы inbound'ов подписки.

Страна определяется по флагу в remark inbound'а (например «⚡VLESS 🇩🇪»),
протокол — по полю protocol из 3x-ui. Админ может переопределить страну,
порядок и видимость inbound'а в карточке сервера.
"""

from __future__ import annotations

import base64
import json
import re
import time
from collections import defaultdict
from typing import Any
from urllib.parse import quote, unquote, urlencode, urlparse, urlunparse

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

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
    "wireguard": "WireGuard-конфигурация · UDP",
    "amneziawg": "AmneziaWG-конфигурация · UDP",
    "mtproto": "Прокси для Telegram",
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

# Дополнительные протоколы, для которых конфигурация собирается через API 3x-ui.
EXTRA_PROTOCOLS = {"wireguard", "amneziawg", "mtproto"}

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


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _first_external_proxy(inbound: dict[str, Any], stream: dict[str, Any]) -> dict[str, Any]:
    for source in (stream.get("externalProxy"), inbound.get("externalProxy")):
        if isinstance(source, list) and source and isinstance(source[0], dict):
            return source[0]
    return {}


def _tls_alpn(tls: dict[str, Any]) -> str:
    raw = tls.get("alpn")
    if isinstance(raw, list):
        return ",".join(str(item) for item in raw if item)
    text = str(raw or "")
    found = re.findall(r"['\"]([^'\"]+)['\"]", text)
    if found:
        return ",".join(found)
    return ",".join(part.strip() for part in text.split(",") if part.strip())


def _build_vless_xhttp_config(
    host: dict[str, Any], inbound: dict[str, Any], client: dict[str, Any]
) -> dict[str, Any] | None:
    settings = _json_dict(inbound.get("settings"))
    stream = _json_dict(inbound.get("streamSettings"))
    network = str(stream.get("network") or "").lower()
    if network != "xhttp":
        return None
    xhttp = stream.get("xhttpSettings") if isinstance(stream.get("xhttpSettings"), dict) else {}
    proxy = _first_external_proxy(inbound, stream)
    server = str(
        proxy.get("dest")
        or xhttp.get("host")
        or _server_hostname(host)
    ).strip()
    port_raw = proxy.get("port") or inbound.get("port")
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        return None
    client_id = str(client.get("id") or "").strip()
    if not client_id or not server:
        return None
    security = str(proxy.get("forceTls") or stream.get("security") or "none").lower()
    if security not in {"tls", "none"}:
        return None
    extra: dict[str, str] = {}
    for source_key in ("mode", "scMaxEachPostBytes", "seqPlacement", "sessionIDPlacement"):
        value = xhttp.get(source_key)
        if value not in (None, ""):
            extra[source_key] = str(value)
    if "seqPlacement" in extra or "sessionIDPlacement" in extra:
        extra["sessionPlacement"] = "path"
    for source_key in ("uplinkHTTPMethod", "xPaddingBytes"):
        value = xhttp.get(source_key)
        if value not in (None, ""):
            extra[source_key] = str(value)
    params: dict[str, str] = {
        "encryption": str(settings.get("encryption") or "none"),
        "extra": json.dumps(extra, ensure_ascii=False, separators=(",", ":")),
        "host": str(xhttp.get("host") or server),
        "mode": str(xhttp.get("mode") or "auto"),
        "path": str(xhttp.get("path") or "/"),
        "security": security,
        "type": "xhttp",
    }
    if xhttp.get("xPaddingBytes"):
        params["x_padding_bytes"] = str(xhttp["xPaddingBytes"])
    flow = str(client.get("flow") or "").strip()
    if flow:
        params["flow"] = flow
    remark = str(inbound.get("remark") or "")
    uri = (
        f"vless://{quote(client_id, safe='')}@{server}:{port}"
        f"?{urlencode(params)}#{quote(remark, safe='')}"
    )
    return {
        "uri": uri,
        "scheme": "vless",
        "protocol": "vless",
        "host": server,
        "port": port,
        "remark": remark,
        "country_code": flag_to_code(remark),
        "inbound_id": int(inbound.get("id") or 0),
    }


def _build_hysteria2_config(
    host: dict[str, Any], inbound: dict[str, Any], client: dict[str, Any]
) -> dict[str, Any] | None:
    stream = _json_dict(inbound.get("streamSettings"))
    tls = stream.get("tlsSettings") if isinstance(stream.get("tlsSettings"), dict) else {}
    hysteria = (
        stream.get("hysteriaSettings")
        if isinstance(stream.get("hysteriaSettings"), dict)
        else {}
    )
    version = str(hysteria.get("version") or "2")
    if version not in {"2", ""}:
        return None
    proxy = _first_external_proxy(inbound, stream)
    server = str(
        tls.get("serverName")
        or proxy.get("dest")
        or _server_hostname(host)
    ).strip()
    port_raw = proxy.get("port") or inbound.get("port")
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        return None
    auth = str(client.get("auth") or "").strip()
    if not auth or not server:
        return None
    params: dict[str, str] = {}
    alpn = _tls_alpn(tls)
    if alpn:
        params["alpn"] = alpn
    tls_extra = _json_dict(tls.get("settings"))
    fingerprint = str(tls_extra.get("fingerprint") or "").strip()
    if fingerprint:
        params["fp"] = fingerprint
    params["security"] = "tls"
    params["sni"] = server
    remark = str(inbound.get("remark") or "")
    uri = (
        f"hysteria2://{quote(auth, safe='')}@{server}:{port}"
        f"?{urlencode(params)}#{quote(remark, safe='')}"
    )
    return {
        "uri": uri,
        "scheme": "hysteria2",
        "protocol": "hysteria",
        "host": server,
        "port": port,
        "remark": remark,
        "country_code": flag_to_code(remark),
        "inbound_id": int(inbound.get("id") or 0),
    }


def _normalize_share_host(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urlparse(raw)
        return parsed.hostname or ""
    if "/" in raw:
        raw = raw.split("/", 1)[0]
    return raw.strip("[]")


def get_panel_nodes(host: dict[str, Any] | None) -> dict[int, dict[str, Any]]:
    """Адреса sub-нод 3x-ui для конфигураций inbound'ов на нодах."""
    if not host:
        return {}
    host_id = int(host.get("id") or 0)
    cache_key = (host_id, str(host.get("panel_url") or ""))
    holder = _cache_holder("shop_panel_nodes")
    now = time.monotonic()
    if holder is not None:
        cached = holder.get(cache_key)
        if cached and now - float(cached[0]) < CACHE_TTL_SECONDS:
            return {int(nid): dict(item) for nid, item in cached[1].items()}
    try:
        response = xui._request(host, "GET", "/nodes/list")
        data = xui._check(response, "Не удалось получить список нод")
    except Exception:
        return {}
    nodes: dict[int, dict[str, Any]] = {}
    for item in data.get("obj") or []:
        if not isinstance(item, dict):
            continue
        try:
            node_id = int(item.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if node_id <= 0:
            continue
        nodes[node_id] = {
            "address": _normalize_share_host(item.get("address")),
            "port": item.get("port"),
        }
    if holder is not None and nodes:
        holder[cache_key] = (now, {nid: dict(item) for nid, item in nodes.items()})
    return nodes


def _resolve_share_host(
    host: dict[str, Any],
    inbound: dict[str, Any],
    nodes: dict[int, dict[str, Any]] | None = None,
) -> str:
    nodes = nodes or {}
    strategy = str(inbound.get("shareAddrStrategy") or "node").strip().lower()
    share = _normalize_share_host(inbound.get("shareAddr"))
    if strategy == "custom" and share:
        return share
    node_id = inbound.get("nodeId")
    if node_id:
        try:
            node = nodes.get(int(node_id))
        except (TypeError, ValueError):
            node = None
        if node and node.get("address"):
            return str(node["address"])
    if strategy == "listen":
        listen = str(inbound.get("listen") or "").strip()
        if listen and listen not in {"0.0.0.0", "::", "*", "localhost", "127.0.0.1"}:
            return _normalize_share_host(listen)
    if share:
        return share
    return _server_hostname(host)


def _wg_public_key(secret_key: str) -> str:
    try:
        private = X25519PrivateKey.from_private_bytes(base64.b64decode(secret_key))
        public = private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        return base64.b64encode(public).decode()
    except Exception:
        return ""


def _on_off(value: Any) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return "on"
    if text in {"0", "false", "no", "off"}:
        return "off"
    return str(value).strip()


def _client_address(client: dict[str, Any]) -> str:
    allowed = client.get("allowedIPs")
    if isinstance(allowed, list) and allowed:
        return str(allowed[0])
    if isinstance(allowed, str) and allowed.strip():
        return allowed.split(",")[0].strip()
    return ""


def _build_wireguard_config(
    host: dict[str, Any],
    inbound: dict[str, Any],
    client: dict[str, Any],
    nodes: dict[int, dict[str, Any]],
) -> dict[str, Any] | None:
    settings = _json_dict(inbound.get("settings"))
    server_public = _wg_public_key(str(settings.get("secretKey") or ""))
    client_private = str(client.get("privateKey") or "").strip()
    client_address = _client_address(client)
    endpoint_host = _resolve_share_host(host, inbound, nodes)
    try:
        port = int(inbound.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not server_public or not client_private or not client_address or not endpoint_host or not port:
        return None
    mtu = settings.get("mtu") or 1420
    keep_alive = client.get("keepAlive") or 25
    conf = "\n".join(
        [
            "[Interface]",
            f"PrivateKey = {client_private}",
            f"Address = {client_address}",
            "DNS = 1.1.1.1, 8.8.8.8",
            f"MTU = {mtu}",
            f"# {client.get('email') or ''}".rstrip(),
            "[Peer]",
            f"PublicKey = {server_public}",
            "AllowedIPs = 0.0.0.0/0, ::/0",
            f"Endpoint = {endpoint_host}:{port}",
            f"PersistentKeepalive = {keep_alive}",
        ]
    )
    remark = str(inbound.get("remark") or "")
    wg_query = urlencode(
        [
            ("address", client_address),
            ("mtu", str(mtu)),
            ("publickey", server_public),
        ]
    )
    share_link = (
        f"wireguard://{quote(client_private, safe='')}@{endpoint_host}:{port}"
        f"?{wg_query}#{quote(remark, safe='')}"
    )
    return {
        "uri": conf,
        "qr": conf,
        "share_link": share_link,
        "scheme": "wireguard",
        "protocol": "wireguard",
        "host": endpoint_host,
        "port": port,
        "remark": remark,
        "country_code": flag_to_code(remark),
        "inbound_id": int(inbound.get("id") or 0),
    }


def _build_amneziawg_config(
    host: dict[str, Any],
    inbound: dict[str, Any],
    client: dict[str, Any],
    nodes: dict[int, dict[str, Any]],
) -> dict[str, Any] | None:
    settings = _json_dict(inbound.get("settings"))
    server = settings.get("server") if isinstance(settings.get("server"), dict) else {}
    server_public = str(server.get("publicKey") or "") or _wg_public_key(
        str(server.get("privateKey") or "")
    )
    client_private = str(client.get("privateKey") or "").strip()
    client_address = _client_address(client)
    endpoint_host = _resolve_share_host(host, inbound, nodes)
    try:
        port = int(inbound.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not server_public or not client_private or not client_address or not endpoint_host or not port:
        return None
    dns_values = [
        str(server.get("primaryDns") or "").strip(),
        str(server.get("secondaryDns") or "").strip(),
    ]
    dns = ", ".join(value for value in dns_values if value)
    lines = ["[Interface]", f"PrivateKey = {client_private}", f"Address = {client_address}"]
    if dns:
        lines.append(f"DNS = {dns}")
    scalar_fields = (
        ("jc", "Jc"),
        ("jmin", "Jmin"),
        ("jmax", "Jmax"),
        ("s1", "S1"),
        ("s2", "S2"),
        ("s3", "S3"),
        ("s4", "S4"),
        ("h1", "H1"),
        ("h2", "H2"),
        ("h3", "H3"),
        ("h4", "H4"),
        ("i1", "I1"),
        ("i2", "I2"),
        ("i3", "I3"),
        ("i4", "I4"),
        ("i5", "I5"),
        ("headerProtectionKey", "HeaderProtectionKey"),
        ("contentPaddingAddition", "ContentPaddingAddition"),
        ("rekeyAfterTime", "RekeyAfterTime"),
        ("rekeyTimeout", "RekeyTimeout"),
        ("rejectAfterTime", "RejectAfterTime"),
        ("keepaliveTimeout", "KeepaliveTimeout"),
        ("maxHandshakeAttempts", "MaxHandshakeAttempts"),
    )
    for source_key, config_key in scalar_fields:
        value = server.get(source_key)
        if value not in (None, ""):
            lines.append(f"{config_key} = {value}")
    toggle_fields = (("randomTrailers", "RandomTrailers"), ("disableCookies", "DisableCookies"))
    for source_key, config_key in toggle_fields:
        if server.get(source_key) not in (None, ""):
            lines.append(f"{config_key} = {_on_off(server.get(source_key))}")
    lines.extend(
        [
            f"# {client.get('email') or ''}".rstrip(),
            "[Peer]",
            f"PublicKey = {server_public}",
            "AllowedIPs = 0.0.0.0/0, ::/0",
            f"Endpoint = {endpoint_host}:{port}",
            "PersistentKeepalive = 25",
        ]
    )
    conf = "\n".join(lines)
    vpn_link = "vpn://" + base64.urlsafe_b64encode(conf.encode("utf-8")).decode().rstrip("=")
    remark = str(inbound.get("remark") or "")
    return {
        "uri": conf,
        "qr": vpn_link,
        "conf": conf,
        "vpn": vpn_link,
        "scheme": "amneziawg",
        "protocol": "amneziawg",
        "host": endpoint_host,
        "port": port,
        "remark": remark,
        "country_code": flag_to_code(remark),
        "inbound_id": int(inbound.get("id") or 0),
    }


def _build_mtproto_config(
    host: dict[str, Any],
    inbound: dict[str, Any],
    client: dict[str, Any],
    nodes: dict[int, dict[str, Any]],
) -> dict[str, Any] | None:
    secret = str(client.get("secret") or "").strip()
    endpoint_host = _resolve_share_host(host, inbound, nodes)
    try:
        port = int(inbound.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not secret or not endpoint_host or not port:
        return None
    link = "tg://proxy?" + urlencode(
        {"server": endpoint_host, "port": str(port), "secret": secret}
    )
    remark = str(inbound.get("remark") or "")
    return {
        "uri": link,
        "qr": link,
        "scheme": "mtproto",
        "protocol": "mtproto",
        "host": endpoint_host,
        "port": port,
        "secret": secret,
        "remark": remark,
        "country_code": flag_to_code(remark),
        "inbound_id": int(inbound.get("id") or 0),
    }


def get_panel_configs(
    host: dict[str, Any] | None, key: dict[str, Any] | None
) -> dict[int, dict[str, Any]]:
    """Резервная сборка конфигураций из данных клиента/inbound'ов 3x-ui.

    Нужна, когда ссылка подписки не отдаёт конфигурации (например, 404 у 3x-ui),
    а также как дополнительный источник для протоколов, которых нет в ответе подписки.
    """
    if not host or not key:
        return {}
    host_id = int(host.get("id") or 0)
    key_id = int(key.get("id") or 0)
    cache_key = (host_id, key_id, str(host.get("inbound_ids") or ""))
    holder = _cache_holder("shop_panel_configs")
    now = time.monotonic()
    if holder is not None:
        cached = holder.get(cache_key)
        if cached and now - float(cached[0]) < CACHE_TTL_SECONDS:
            return {int(iid): dict(item) for iid, item in cached[1].items()}
    try:
        raw = xui.raw_inbounds(host)
    except Exception:
        return {}
    by_id = {
        int(item["id"]): item
        for item in raw
        if item.get("id") is not None
    }
    nodes = (
        get_panel_nodes(host)
        if any(item.get("nodeId") for item in by_id.values())
        else {}
    )
    email = str(key.get("email") or "")
    client_uuid = str(key.get("client_uuid") or "")
    result: dict[int, dict[str, Any]] = {}
    for inbound_id in db.parse_inbound_ids(host.get("inbound_ids") or ""):
        inbound = by_id.get(inbound_id)
        if not inbound or not inbound.get("enable", True):
            continue
        settings = _json_dict(inbound.get("settings"))
        clients = settings.get("clients")
        if not isinstance(clients, list):
            continue
        client = next(
            (
                item
                for item in clients
                if isinstance(item, dict)
                and (
                    (email and str(item.get("email") or "") == email)
                    or (client_uuid and str(item.get("id") or "") == client_uuid)
                )
            ),
            None,
        )
        if not client or not client.get("enable", True):
            continue
        protocol = protocol_key(inbound.get("protocol"))
        config: dict[str, Any] | None = None
        if protocol == "vless":
            config = _build_vless_xhttp_config(host, inbound, client)
        elif protocol in {"hysteria", "hysteria2"}:
            config = _build_hysteria2_config(host, inbound, client)
        elif protocol == "wireguard":
            config = _build_wireguard_config(host, inbound, client, nodes)
        elif protocol in {"amneziawg", "amnezia"}:
            config = _build_amneziawg_config(host, inbound, client, nodes)
        elif protocol == "mtproto":
            config = _build_mtproto_config(host, inbound, client, nodes)
        if config:
            result[inbound_id] = config
    if holder is not None and result:
        holder[cache_key] = (now, {iid: dict(item) for iid, item in result.items()})
    return result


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

    def take_config(
        protocol: str, port: Any, country_code: str, inbound_id: int
    ) -> dict[str, Any] | None:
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
        if protocol in LINK_PROTOCOLS:
            from_subscription = [
                pair for pair in candidates if pair[1].get("inbound_id") is None
            ]
            if from_subscription:
                candidates = from_subscription
            else:
                selected = [
                    pair
                    for pair in candidates
                    if pair[1].get("inbound_id") is not None
                    and int(pair[1].get("inbound_id") or 0) == int(inbound_id)
                ]
                if selected:
                    index, chosen = selected[0]
                    used_configs.add(index)
                    return chosen
                return None
        by_inbound = [
            pair
            for pair in candidates
            if pair[1].get("inbound_id") is not None
            and int(pair[1].get("inbound_id") or 0) == int(inbound_id)
        ]
        if by_inbound:
            index, chosen = by_inbound[0]
            used_configs.add(index)
            return chosen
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
        if protocol not in LINK_PROTOCOLS and protocol not in EXTRA_PROTOCOLS:
            # Mixed / HTTP и прочие неподдерживаемые протоколы пока не выводим.
            continue
        inbound_meta = meta.get(inbound_id, {})
        if inbound_meta and not int(inbound_meta.get("is_visible", 1)):
            continue
        code, name = resolve_country(inbound.get("remark"), host, inbound_meta)
        if not (code or name):
            continue
        explicit_order = int(inbound_meta.get("sort_order") or 0) if inbound_meta else 0
        order = explicit_order if explicit_order > 0 else (index + 1) * 10
        matched_config = take_config(protocol, inbound.get("port"), code, inbound_id)
        if protocol in EXTRA_PROTOCOLS and not matched_config:
            # Дополнительный протокол показываем, только если смогли собрать его конфиг.
            continue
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
                "kind": "link" if protocol in LINK_PROTOCOLS else "config",
                "country_key": code or name,
                "country_code": code,
                "country_name": name,
                "order": order,
                "endpoint": endpoint,
                "config": matched_config.get("uri", "") if matched_config else "",
                "qr": (
                    matched_config.get("qr") or matched_config.get("uri", "")
                    if matched_config
                    else ""
                ),
                "meta": matched_config or {},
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
                "kind": row["kind"],
                "endpoints": [],
                "config": row["config"],
                "qr": row["qr"],
                "meta": dict(row["meta"]) if row["meta"] else {},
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
    has_extra_protocols = any(
        protocol_key(item.get("protocol")) in EXTRA_PROTOCOLS
        for item in raw_inbounds
    )
    if key and has_extra_protocols:
        try:
            fallback = get_panel_configs(host, key)
            if fallback:
                configs = configs + list(fallback.values())
        except Exception:
            pass
    try:
        data = build_extended(host, raw_inbounds, configs)
    except Exception:
        return None
    if data and key:
        has_missing_config = any(
            not proto.get("config")
            for country in data.get("countries") or []
            for proto in country.get("protocols") or []
        )
        if has_missing_config:
            try:
                fallback = get_panel_configs(host, key)
                if fallback:
                    data = build_extended(
                        host, raw_inbounds, configs + list(fallback.values())
                    )
            except Exception:
                pass
    return data


def config_for_inbound(
    host: dict[str, Any] | None,
    key: dict[str, Any] | None,
    inbound_id: int,
) -> dict[str, Any] | None:
    """Возвращает конкретную конфигурацию (URI) для QR-кода протокола/страны."""
    if not host or not key:
        return None
    data = extended_connection(host, key)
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
                    "qr": proto.get("qr") or proto["config"],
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
