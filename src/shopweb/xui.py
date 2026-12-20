"""Клиент API панели 3x-ui (без сторонних SDK).

Поддерживает актуальные эндпоинты /panel/api/clients/* и откат к старым
/panel/api/inbounds/*Client для совместимости с разными версиями панели.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
import urllib3

from . import db

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
logger = logging.getLogger(__name__)

TIMEOUT = 20


class PanelError(RuntimeError):
    """Ошибка при обращении к панели 3x-ui."""


def _base(host: dict[str, Any]) -> str:
    url = (host.get("panel_url") or "").strip().rstrip("/")
    if url.endswith("/panel"):
        url = url[: -len("/panel")]
    return url


def _api(host: dict[str, Any]) -> str:
    return f"{_base(host)}/panel/api"


def _headers(host: dict[str, Any]) -> dict[str, str]:
    token = (host.get("api_token") or "").strip()
    if not token:
        raise PanelError("Не задан API-токен панели 3x-ui")
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _verify(host: dict[str, Any]) -> bool:
    return bool(host.get("verify_tls"))


def _request(
    host: dict[str, Any],
    method: str,
    path: str,
    *,
    json_body: Any = None,
    timeout: int = TIMEOUT,
) -> requests.Response:
    url = f"{_api(host)}{path}"
    try:
        return requests.request(
            method,
            url,
            headers=_headers(host),
            json=json_body,
            timeout=timeout,
            verify=_verify(host),
        )
    except requests.RequestException as exc:
        raise PanelError(f"Панель недоступна: {exc}") from exc


def _json(resp: requests.Response) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError:
        snippet = (resp.text or "")[:200]
        raise PanelError(f"Панель вернула не JSON (HTTP {resp.status_code}): {snippet}")
    if not isinstance(data, dict):
        raise PanelError("Неожиданный формат ответа панели")
    return data


def _check(resp: requests.Response, action: str) -> dict[str, Any]:
    data = _json(resp)
    if resp.status_code not in (200, 201) or data.get("success") is False:
        message = data.get("msg") or data.get("message") or resp.text[:200]
        raise PanelError(f"{action}: {message} (HTTP {resp.status_code})")
    return data


def inbounds(host: dict[str, Any]) -> list[dict[str, Any]]:
    resp = _request(host, "GET", "/inbounds/list")
    data = _check(resp, "Не удалось получить inbound'ы")
    result = []
    for inbound in data.get("obj") or []:
        settings = inbound.get("settings")
        if isinstance(settings, str):
            try:
                settings = json.loads(settings)
            except ValueError:
                settings = {}
        clients = settings.get("clients", []) if isinstance(settings, dict) else []
        result.append(
            {
                "id": inbound.get("id"),
                "remark": inbound.get("remark") or "",
                "protocol": inbound.get("protocol") or "",
                "port": inbound.get("port"),
                "enable": bool(inbound.get("enable", True)),
                "clients": len(clients),
            }
        )
    return result


def raw_inbounds(host: dict[str, Any]) -> list[dict[str, Any]]:
    """Полные объекты inbound'ов из панели (с streamSettings и клиентами)."""
    resp = _request(host, "GET", "/inbounds/list")
    data = _check(resp, "Не удалось получить inbound'ы")
    return [
        inbound
        for inbound in (data.get("obj") or [])
        if isinstance(inbound, dict)
    ]


def test_connection(host: dict[str, Any]) -> dict[str, Any]:
    try:
        items = inbounds(host)
        return {"ok": True, "inbounds": items}
    except PanelError as exc:
        return {"ok": False, "error": str(exc)}


def _client_traffic(
    host: dict[str, Any], email: str
) -> tuple[bool, dict[str, Any] | None]:
    """Возвращает (поддерживает ли панель endpoint, строка трафика клиента).

    В 3x-ui v3 есть точный endpoint /clients/traffic/{email}, где одна строка
    на клиента. На старых панелях его нет — тогда Supported=False и вызывающий
    код использует разбор /inbounds/list.
    """
    quoted = requests.utils.quote(email, safe="")
    try:
        resp = _request(host, "GET", f"/clients/traffic/{quoted}")
    except PanelError:
        return False, None
    if resp.status_code != 200:
        return False, None
    try:
        data = resp.json()
    except ValueError:
        return False, None
    if not isinstance(data, dict) or not data.get("success"):
        return False, None
    obj = data.get("obj")
    return True, obj if isinstance(obj, dict) else None


def client_traffic(host: dict[str, Any], email: str) -> dict[str, Any] | None:
    """Точная строка трафика клиента из /clients/traffic (3x-ui v3)."""
    supported, usage = _client_traffic(host, email)
    return usage if supported else None


def traffic_used(host: dict[str, Any], email: str) -> int:
    """Суммарный up+down клиента.

    Сначала используется точный /clients/traffic/{email}. В старых панелях
    статистика берётся из /inbounds/list, где одна и та же строка клиента
    повторяется в каждом inbound'е, к которому он привязан, поэтому строки
    дедуплицируются по id (иначе трафик считался бы N раз).
    """
    supported, usage = _client_traffic(host, email)
    if supported:
        if not usage:
            return 0
        try:
            return max(0, int(usage.get("up") or 0)) + max(
                0, int(usage.get("down") or 0)
            )
        except (TypeError, ValueError):
            return 0

    resp = _request(host, "GET", "/inbounds/list")
    data = _check(resp, "Не удалось получить статистику трафика")
    total = 0
    seen: set[tuple[str, str]] = set()
    for inbound in data.get("obj") or []:
        for stat in inbound.get("clientStats") or []:
            if stat.get("email") != email:
                continue
            stat_id = stat.get("id")
            dedupe_key = (
                ("id", str(stat_id))
                if stat_id not in (None, "")
                else ("inbound", str(inbound.get("id")))
            )
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            try:
                total += max(0, int(stat.get("up") or 0))
                total += max(0, int(stat.get("down") or 0))
            except (TypeError, ValueError):
                continue
    return total


def client_last_online(host: dict[str, Any], email: str) -> int:
    """Время последнего подключения клиента (Unix ms), 0 если ещё не был онлайн."""
    supported, usage = _client_traffic(host, email)
    if supported:
        try:
            return int((usage or {}).get("lastOnline") or 0)
        except (TypeError, ValueError):
            return 0
    try:
        resp = _request(host, "GET", "/inbounds/list")
        data = _check(resp, "Не удалось получить статистику трафика")
    except PanelError:
        return 0
    latest = 0
    for inbound in data.get("obj") or []:
        for stat in inbound.get("clientStats") or []:
            if stat.get("email") != email:
                continue
            try:
                latest = max(latest, int(stat.get("lastOnline") or 0))
            except (TypeError, ValueError):
                continue
    return latest


def client_ips(host: dict[str, Any], email: str) -> list[dict[str, Any]] | None:
    """Возвращает IP-адреса клиента и время последнего подключения."""
    quoted = requests.utils.quote(email, safe="")
    for method, path in (
        ("POST", f"/clients/ips/{quoted}"),
        ("GET", f"/clients/ips/{quoted}"),
    ):
        try:
            resp = _request(host, method, path)
        except PanelError:
            continue
        if resp.status_code != 200:
            continue
        try:
            data = resp.json()
        except ValueError:
            continue
        if not data.get("success"):
            continue
        items = data.get("obj") or []
        if not isinstance(items, list):
            return []
        found: dict[str, dict[str, Any]] = {}
        for item in items:
            ip = ""
            timestamp: int | None = None
            if isinstance(item, dict):
                ip = str(item.get("ip") or item.get("IP") or "").strip()
                raw_ts = item.get("lastSeen") or item.get("timestamp") or item.get("last_seen")
                try:
                    timestamp = int(raw_ts) if raw_ts not in (None, "") else None
                except (TypeError, ValueError):
                    timestamp = None
            elif isinstance(item, str):
                text = item.strip()
                if not text or text.lower() == "no ip record":
                    continue
                match = re.match(r"^(.*?)\s*\((\d+)\)\s*$", text)
                if match:
                    ip = match.group(1).strip()
                    try:
                        timestamp = int(match.group(2))
                    except ValueError:
                        timestamp = None
                else:
                    ip = text
            if not ip:
                continue
            if timestamp and timestamp > 10**12:
                timestamp //= 1000
            last_seen = ""
            if timestamp and timestamp > 0:
                last_seen = datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(
                    timespec="seconds"
                )
            current = found.get(ip)
            if current is None or (last_seen and last_seen > current.get("last_seen", "")):
                found[ip] = {"ip": ip, "last_seen": last_seen}
        return sorted(
            found.values(),
            key=lambda entry: entry.get("last_seen") or "",
            reverse=True,
        )
    return None


def clear_client_ips(host: dict[str, Any], email: str) -> bool:
    """Сбрасывает накопленный журнал IP клиента в 3x-ui."""
    quoted = requests.utils.quote(email, safe="")
    resp = _request(host, "POST", f"/clients/clearIps/{quoted}")
    _check(resp, "Не удалось сбросить IP-адреса")
    return True


def reset_client_traffic(host: dict[str, Any], email: str) -> bool:
    """Обнуляет счётчики использованного трафика клиента в 3x-ui."""
    quoted = requests.utils.quote(email, safe="")
    resp = _request(host, "POST", f"/clients/resetTraffic/{quoted}")
    _check(resp, "Не удалось сбросить трафик")
    return True


def client_hwids(host: dict[str, Any], email: str) -> list[dict[str, Any]] | None:
    """Возвращает HWID-устройства клиента из современного API 3x-ui."""
    quoted = requests.utils.quote(email, safe="")
    for method, path in (
        ("POST", f"/clients/hwids/{quoted}"),
        ("GET", f"/clients/hwids/{quoted}"),
    ):
        try:
            resp = _request(host, method, path)
        except PanelError:
            continue
        if resp.status_code != 200:
            continue
        try:
            data = resp.json()
        except ValueError:
            continue
        if not data.get("success"):
            continue
        items = data.get("obj") or []
        if not isinstance(items, list):
            return []
        result: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                device_id = int(item.get("id"))
            except (TypeError, ValueError):
                continue
            hwid = str(item.get("hwid") or item.get("HWID") or "").strip()
            label = str(
                item.get("deviceModel")
                or item.get("platform")
                or item.get("os")
                or item.get("userAgent")
                or ""
            ).strip()
            raw_ts = (
                item.get("lastSeen")
                if item.get("lastSeen") is not None
                else item.get("last_seen") or item.get("timestamp")
            )
            last_seen = ""
            try:
                timestamp = int(raw_ts) if raw_ts not in (None, "") else 0
            except (TypeError, ValueError):
                timestamp = 0
            if timestamp > 10**12:
                timestamp //= 1000
            if timestamp > 0:
                last_seen = datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(
                    timespec="seconds"
                )
            result.append(
                {
                    "id": device_id,
                    "hwid": hwid,
                    "label": label,
                    "last_seen": last_seen,
                    "blocked": bool(item.get("blocked")),
                }
            )
        return sorted(
            result,
            key=lambda entry: entry.get("last_seen") or "",
            reverse=True,
        )
    return None


def clear_client_hwids(host: dict[str, Any], email: str) -> bool:
    """Отвязывает все HWID-устройства клиента в 3x-ui."""
    quoted = requests.utils.quote(email, safe="")
    resp = _request(host, "DELETE", f"/clients/hwids/{quoted}")
    _check(resp, "Не удалось сбросить HWID-устройства")
    return True


def delete_client_hwid(host: dict[str, Any], email: str, device_id: int) -> bool:
    """Отвязывает одно HWID-устройство клиента в 3x-ui."""
    quoted = requests.utils.quote(email, safe="")
    resp = _request(host, "DELETE", f"/clients/hwids/{quoted}/{int(device_id)}")
    _check(resp, "Не удалось отвязать устройство")
    return True


def device_count(host: dict[str, Any], email: str) -> int | None:
    """Количество IP, с которых клиент подключался (современный API 3x-ui)."""
    ips = client_ips(host, email)
    if ips is not None:
        return len(ips)
    # Старые панели: хотя бы понимаем, подключён ли клиент сейчас.
    try:
        resp = _request(host, "POST", "/clients/onlines")
        if resp.status_code == 200:
            online = resp.json().get("obj") or []
            return 1 if email in online else 0
    except (PanelError, ValueError):
        pass
    return None


def get_client(host: dict[str, Any], email: str) -> dict[str, Any] | None:
    try:
        resp = _request(host, "GET", f"/clients/get/{requests.utils.quote(email, safe='')}")
    except PanelError:
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    if not data.get("success") or not data.get("obj"):
        return None
    obj = data["obj"]
    client = obj.get("client") if isinstance(obj, dict) else None
    return client if isinstance(client, dict) else None


def rename_client_email(host: dict[str, Any], old_email: str, new_email: str) -> bool:
    """Меняет email клиента, сохраняя UUID, subId, лимиты, срок и трафик."""
    old_quoted = requests.utils.quote(old_email, safe="")
    resp = _request(
        host,
        "POST",
        f"/clients/update/{old_quoted}",
        json_body={"email": new_email},
    )
    _check(resp, "Не удалось переименовать клиента")
    return True


def _inbound_ids(host: dict[str, Any]) -> list[int]:
    ids = db.parse_inbound_ids(host.get("inbound_ids"))
    if not ids:
        raise PanelError("В настройках хоста не указаны ID inbound'ов")
    return ids


def _client_payload(
    *,
    email: str,
    client_uuid: str,
    sub_token: str,
    expiry_ms: int | None,
    flow: str,
    existing: dict[str, Any] | None = None,
    device_limit: int | None = None,
    device_limit_type: str = "ip",
    traffic_limit_gb: int | None = None,
) -> dict[str, Any]:
    existing = existing or {}
    limit_type = device_limit_type if device_limit_type in {"ip", "hwid"} else "ip"
    if device_limit is None:
        limit_ip = int(existing.get("limitIp") or 0)
        limit_hwid = int(existing.get("limitHwid") or 0)
    else:
        limit = max(0, int(device_limit))
        limit_ip = limit if limit_type == "ip" else 0
        limit_hwid = limit if limit_type == "hwid" else 0
    if traffic_limit_gb is None:
        total_gb = int(existing.get("totalGB") or 0)
    else:
        total_gb = max(0, int(traffic_limit_gb)) * 1024 ** 3
    return {
        "email": email,
        "uuid": client_uuid,
        "subId": sub_token,
        "totalGB": total_gb,
        "expiryTime": int(expiry_ms) if expiry_ms is not None else int(existing.get("expiryTime") or 0),
        "tgId": int(existing.get("tgId") or 0),
        "limitIp": max(0, limit_ip),
        "limitHwid": max(0, limit_hwid),
        "enable": True,
        "flow": existing.get("flow") or flow or "",
    }


def _add_client_fallback(host: dict[str, Any], client: dict[str, Any], ids: list[int]) -> None:
    errors = []
    for inbound_id in ids:
        body = {"id": inbound_id, "settings": json.dumps({"clients": [client]}, ensure_ascii=False)}
        resp = _request(host, "POST", "/inbounds/addClient", json_body=body)
        try:
            _check(resp, f"Не удалось добавить клиента в inbound {inbound_id}")
        except PanelError as exc:
            errors.append(str(exc))
    if errors:
        raise PanelError("; ".join(errors))


def _update_client_fallback(host: dict[str, Any], client: dict[str, Any], ids: list[int]) -> None:
    errors = []
    for inbound_id in ids:
        body = {"id": inbound_id, "settings": json.dumps({"clients": [client]}, ensure_ascii=False)}
        resp = _request(
            host,
            "POST",
            f"/inbounds/updateClient/{client['uuid']}",
            json_body=body,
        )
        try:
            _check(resp, f"Не удалось обновить клиента в inbound {inbound_id}")
        except PanelError as exc:
            errors.append(str(exc))
    if errors:
        raise PanelError("; ".join(errors))


def upsert_client(
    host: dict[str, Any],
    *,
    email: str,
    expiry_ms: int | None = None,
    client_uuid: str = "",
    sub_token: str = "",
    device_limit: int | None = None,
    device_limit_type: str = "ip",
    traffic_limit_gb: int | None = None,
) -> dict[str, Any]:
    """Создаёт или обновляет клиента во всех inbound'ах хоста.

    expiry_ms=None сохраняет текущий срок клиента (нужно для точечного обновления лимитов).
    """
    ids = _inbound_ids(host)
    existing = get_client(host, email)
    if expiry_ms is None and existing is None:
        raise PanelError("Клиент не найден в панели 3x-ui")
    client_uuid = client_uuid or (existing or {}).get("uuid") or str(uuid.uuid4())
    sub_token = (
        sub_token
        or (existing or {}).get("subId")
        or (existing or {}).get("subscription")
        or secrets.token_hex(12)
    )
    payload = _client_payload(
        email=email,
        client_uuid=client_uuid,
        sub_token=sub_token,
        expiry_ms=expiry_ms,
        flow=(host.get("flow") or "").strip(),
        existing=existing,
        device_limit=device_limit,
        device_limit_type=device_limit_type,
        traffic_limit_gb=traffic_limit_gb,
    )
    created = existing is None

    if created:
        body = {"client": payload, "inboundIds": ids}
        resp = _request(host, "POST", "/clients/add", json_body=body)
        try:
            _check(resp, "Не удалось создать клиента")
        except PanelError:
            _add_client_fallback(host, payload, ids)
    else:
        body = dict(payload)
        body["inboundIds"] = ids
        resp = _request(
            host,
            "POST",
            f"/clients/update/{requests.utils.quote(email, safe='')}",
            json_body=body,
        )
        try:
            _check(resp, "Не удалось обновить клиента")
        except PanelError:
            _update_client_fallback(host, payload, ids)

    # 3x-ui может сам сгенерировать UUID/subId (и игнорировать переданные при
    # создании), поэтому возвращаем фактическую идентичность из панели, иначе
    # в БД магазина останется чужой UUID и операции удаления/переноса клиента
    # по UUID перестанут совпадать с панелью.
    actual = get_client(host, email) or {}
    actual_uuid = str(actual.get("uuid") or client_uuid)
    actual_sub_token = str(
        actual.get("subId") or actual.get("subscription") or sub_token
    )
    actual_expiry = actual.get("expiryTime")
    try:
        resolved_expiry = int(actual_expiry) if actual_expiry is not None else None
    except (TypeError, ValueError):
        resolved_expiry = None
    if resolved_expiry is None:
        resolved_expiry = (
            int(expiry_ms)
            if expiry_ms is not None
            else int((existing or {}).get("expiryTime") or 0)
        )
    return {
        "uuid": actual_uuid,
        "sub_token": actual_sub_token,
        "expiry_ms": resolved_expiry,
        "created": created,
        "email": email,
        "flow": payload.get("flow") or "",
    }


def delete_client(host: dict[str, Any], email: str, client_uuid: str = "") -> bool:
    try:
        resp = _request(host, "POST", f"/clients/del/{requests.utils.quote(email, safe='')}")
        if resp.status_code in (200, 201):
            try:
                data = resp.json()
                if data.get("success") is not False:
                    return True
            except ValueError:
                return True
    except PanelError:
        pass
    client = get_client(host, email)
    client_uuid = client_uuid or (client or {}).get("uuid") or ""
    if not client_uuid:
        return False
    for inbound_id in _inbound_ids(host):
        try:
            resp = _request(
                host,
                "POST",
                f"/inbounds/{inbound_id}/delClient/{client_uuid}",
            )
            if resp.status_code in (200, 201):
                return True
        except PanelError:
            continue
    return False


def attach_client_to_inbounds(
    host: dict[str, Any],
    inbound_ids: list[int],
    email: str,
) -> int:
    """Добавляет существующего клиента в указанные inbound'ы."""
    ids = [int(inbound_id) for inbound_id in inbound_ids]
    if not ids or not email:
        return 0
    try:
        resp = _request(
            host,
            "POST",
            f"/clients/{requests.utils.quote(email, safe='')}/attach",
            json_body={"inboundIds": ids},
        )
        data = resp.json()
        if resp.status_code in (200, 201) and data.get("success") is not False:
            return len(ids)
    except (PanelError, ValueError):
        pass
    return 0


def remove_client_from_inbounds(
    host: dict[str, Any],
    inbound_ids: list[int],
    client_uuid: str,
    email: str = "",
) -> int:
    """Удаляет клиента из указанных inbound'ов, не удаляя его глобально."""
    ids = [int(inbound_id) for inbound_id in inbound_ids]
    if not ids:
        return 0
    if email:
        try:
            resp = _request(
                host,
                "POST",
                f"/clients/{requests.utils.quote(email, safe='')}/detach",
                json_body={"inboundIds": ids},
            )
            data = resp.json()
            if resp.status_code in (200, 201) and data.get("success") is not False:
                return len(ids)
        except (PanelError, ValueError):
            pass
    uuid_value = (client_uuid or "").strip()
    if not uuid_value and email:
        client = get_client(host, email)
        uuid_value = str((client or {}).get("uuid") or "")
    if not uuid_value:
        return 0
    removed = 0
    for inbound_id in ids:
        try:
            resp = _request(
                host,
                "POST",
                f"/inbounds/{int(inbound_id)}/delClient/{requests.utils.quote(uuid_value, safe='')}",
            )
            if resp.status_code in (200, 201):
                try:
                    data = resp.json()
                except ValueError:
                    removed += 1
                    continue
                if data.get("success") is not False:
                    removed += 1
        except PanelError:
            continue
    return removed


def expiry_from_client(client: dict[str, Any]) -> str | None:
    raw = client.get("expiryTime")
    try:
        ms = int(raw)
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="seconds")


def ms_from_iso(value: str, *, unlimited: bool = False) -> int:
    if unlimited:
        return 0
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def add_months(base: datetime, months: int) -> datetime:
    """Прибавляет месяцы, сохраняя корректное число дней (30 дней на месяц)."""
    return base + timedelta(days=30 * int(months))
