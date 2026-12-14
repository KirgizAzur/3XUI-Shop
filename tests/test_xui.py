from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from shopweb import db, provisioning, xui
from shopweb.durations import add_duration


class FakePanelState:
    def __init__(self):
        self.requests = []
        self.clients = {}
        self.fail_new_add = False
        self.rewrite_uuid = False
        self.traffic = {}


class Handler(BaseHTTPRequestHandler):
    state: FakePanelState

    def log_message(self, *args):  # noqa: D401 - тишина в тестах
        return

    def _send(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self):
        self.state.requests.append((self.command, self.path, self.headers.get("Authorization")))

    def do_GET(self):
        self._record()
        if self.path.endswith("/inbounds/list"):
            self._send(200, {
                "success": True,
                "obj": [{
                    "id": 1, "remark": "Test", "protocol": "vless", "port": 443,
                    "enable": True, "settings": json.dumps({"clients": []}),
                    "clientStats": [
                        {
                            "email": email,
                            "up": client.get("up", 0),
                            "down": client.get("down", 0),
                        }
                        for email, client in self.state.clients.items()
                    ],
                }],
            })
            return
        if "/clients/traffic/" in self.path:
            from urllib.parse import unquote

            email = unquote(self.path.rsplit("/", 1)[-1])
            row = self.state.traffic.get(email)
            if row is not None:
                self._send(200, {"success": True, "obj": {"email": email, **row}})
            else:
                self._send(404, {"success": False})
            return
        if "/clients/get/" in self.path:
            from urllib.parse import unquote

            email = unquote(self.path.rsplit("/", 1)[-1])
            client = self.state.clients.get(email)
            if client:
                self._send(200, {"success": True, "obj": {"client": client}})
            else:
                self._send(404, {"success": False, "msg": "not found"})
            return
        self._send(404, {"success": False})

    def do_POST(self):
        self._record()
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path.endswith("/clients/add"):
            if self.state.fail_new_add:
                self._send(404, {"success": False, "msg": "no endpoint"})
                return
            client = body.get("client") or {}
            assert body.get("inboundIds") == [1, 2]
            if self.state.rewrite_uuid:
                client["uuid"] = "panel-" + str(client.get("uuid") or "")
            self.state.clients[client.get("email")] = client
            self._send(200, {"success": True, "msg": "added"})
            return
        if "/clients/update/" in self.path:
            client = body
            self.state.clients[client.get("email")] = client
            self._send(200, {"success": True, "msg": "updated"})
            return
        if "/clients/del/" in self.path:
            from urllib.parse import unquote

            email = unquote(self.path.rsplit("/", 1)[-1])
            self.state.clients.pop(email, None)
            self._send(200, {"success": True, "msg": "deleted"})
            return
        if self.path.endswith("/inbounds/addClient"):
            client = (body.get("settings") and json.loads(body["settings"])["clients"][0]) or {}
            self.state.clients[client.get("email")] = client
            self._send(200, {"success": True, "msg": "added legacy"})
            return
        self._send(404, {"success": False})


@pytest.fixture()
def panel():
    state = FakePanelState()
    handler = type("TestHandler", (Handler,), {"state": state})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state, server.server_address[1]
    server.shutdown()
    thread.join(timeout=3)


def make_host(port: int) -> dict:
    return {
        "panel_url": f"http://127.0.0.1:{port}",
        "api_token": "secret-token",
        "inbound_ids": "1,2",
        "verify_tls": 0,
        "flow": "",
    }


class FakeResponse:
    def __init__(self, status_code: int, data: dict):
        self.status_code = status_code
        self._data = data
        self.text = json.dumps(data)

    def json(self):
        return self._data


def test_upsert_client_returns_panel_identity(panel):
    state, port = panel
    state.rewrite_uuid = True
    host = make_host(port)
    created = xui.upsert_client(host, email="identity@test.local", expiry_ms=1893456000000)
    assert created["uuid"].startswith("panel-")
    assert state.clients["identity@test.local"]["uuid"] == created["uuid"]


def test_traffic_used_prefers_exact_client_endpoint(monkeypatch):
    calls = []

    def fake_request(host, method, path, **kwargs):
        calls.append(path)
        return FakeResponse(
            200, {"success": True, "obj": {"up": 100, "down": 250, "lastOnline": 123}}
        )

    monkeypatch.setattr(xui, "_request", fake_request)
    assert xui.traffic_used({}, "a@test.local") == 350
    assert xui.client_last_online({}, "a@test.local") == 123
    assert xui.client_traffic({}, "a@test.local")["down"] == 250
    assert calls[0].startswith("/clients/traffic/")


def test_traffic_used_fallback_deduplicates_inbounds(monkeypatch):
    def fake_request(host, method, path, **kwargs):
        if path.startswith("/clients/traffic/"):
            return FakeResponse(404, {"success": False})
        if path == "/inbounds/list":
            return FakeResponse(
                200,
                {
                    "success": True,
                    "obj": [
                        {
                            "id": 1,
                            "clientStats": [
                                {"id": 10, "email": "a@test.local", "up": 100, "down": 200}
                            ],
                        },
                        {
                            "id": 2,
                            "clientStats": [
                                {"id": 10, "email": "a@test.local", "up": 100, "down": 200}
                            ],
                        },
                        {
                            "id": 3,
                            "clientStats": [
                                {"id": 11, "email": "a@test.local", "up": 5, "down": 7},
                                {"id": 12, "email": "other@test.local", "up": 999, "down": 999},
                            ],
                        },
                    ],
                },
            )
        return FakeResponse(404, {"success": False})

    monkeypatch.setattr(xui, "_request", fake_request)
    assert xui.traffic_used({}, "a@test.local") == 312


def test_test_connection_and_add_client(panel):
    state, port = panel
    host = make_host(port)
    result = xui.test_connection(host)
    assert result["ok"] is True
    assert result["inbounds"][0]["id"] == 1

    created = xui.upsert_client(host, email="a@test.local", expiry_ms=1893456000000)
    assert created["uuid"]
    assert created["sub_token"]
    assert created["created"] is True
    assert state.clients["a@test.local"]["expiryTime"] == 1893456000000
    assert all(req[2] == "Bearer secret-token" for req in state.requests)


def test_fallback_to_legacy_add(panel):
    state, port = panel
    state.fail_new_add = True
    host = make_host(port)
    created = xui.upsert_client(host, email="legacy@test.local", expiry_ms=1893456000000)
    assert created["created"] is True
    assert any(req[1].endswith("/inbounds/addClient") for req in state.requests)


def test_delete_client(panel):
    state, port = panel
    host = make_host(port)
    xui.upsert_client(host, email="del@test.local", expiry_ms=1893456000000)
    assert "del@test.local" in state.clients
    assert xui.delete_client(host, "del@test.local") is True
    assert "del@test.local" not in state.clients


def test_provisioning_end_to_end(app, panel):
    state, port = panel
    user, _ = db.create_user("buyer@test.local", "hash", "Покупатель")
    host_id = db.create_host(
        "Amsterdam", f"http://127.0.0.1:{port}", "secret-token", "1,2",
        subscription_base="https://sub.test/sub/{token}",
    )
    plan_id = db.create_plan(host_id, "1 месяц", 1, 299)
    order = db.create_order(
        user_id=user["id"], kind="purchase", amount=299, discount=0, total=299,
        plan_id=plan_id, host_id=host_id, months=1, payment_method="manual",
        status="paid", payment_id="manual:test",
    )
    result = provisioning.fulfill_order(order["id"], method="manual")
    assert result["ok"] is True
    key = db.get_key(result["key_id"])
    assert key["expiry_at"]
    assert key["sub_token"]
    assert key["plan_id"] == plan_id
    assert db.get_order(order["id"])["status"] == "completed"

    first_expiry = key["expiry_at"]
    extend = db.create_order(
        user_id=user["id"], kind="purchase", amount=299, discount=0, total=299,
        plan_id=plan_id, host_id=host_id, key_id=key["id"], months=1,
        payment_method="manual", status="paid", payment_id="manual:test-2",
    )
    extended = provisioning.fulfill_order(extend["id"], method="manual")
    assert extended["ok"] is True
    assert db.get_key(key["id"])["expiry_at"] > first_expiry


def test_concurrent_renewals_both_extend_key(app, panel, monkeypatch):
    state, port = panel
    user, _ = db.create_user("concurrent@test.local", "hash", "Параллельный")
    host_id = db.create_host(
        "Concurrent host", f"http://127.0.0.1:{port}", "secret-token", "1,2",
    )
    plan_id = db.create_plan(host_id, "1 месяц", 1, 299)
    initial = db.create_order(
        user_id=user["id"], kind="purchase", amount=299, discount=0, total=299,
        plan_id=plan_id, host_id=host_id, months=1, payment_method="manual",
        status="paid", payment_id="manual:concurrent-initial",
    )
    initial_result = provisioning.fulfill_order(initial["id"], method="manual")
    assert initial_result["ok"] is True
    key_id = int(initial_result["key_id"])
    first_expiry = db.get_key(key_id)["expiry_at"]

    renewals = []
    for index in (1, 2):
        renewals.append(db.create_order(
            user_id=user["id"], kind="purchase", amount=299, discount=0, total=299,
            plan_id=plan_id, host_id=host_id, key_id=key_id, months=1,
            payment_method="manual", status="paid",
            payment_id=f"manual:concurrent-renew-{index}",
        ))

    original_upsert = xui.upsert_client
    first_entered = threading.Event()
    release_first = threading.Event()
    call_lock = threading.Lock()
    upsert_calls = []

    def slow_upsert(*args, **kwargs):
        with call_lock:
            upsert_calls.append(kwargs.get("email"))
            is_first = len(upsert_calls) == 1
        if is_first:
            first_entered.set()
            assert release_first.wait(10)
        return original_upsert(*args, **kwargs)

    monkeypatch.setattr(xui, "upsert_client", slow_upsert)
    results: dict[str, dict] = {}

    def run_renewal(order_id: int, label: str) -> None:
        results[label] = provisioning.fulfill_order(order_id, method="manual")

    first_thread = threading.Thread(
        target=run_renewal, args=(renewals[0]["id"], "first"), daemon=True,
    )
    first_thread.start()
    assert first_entered.wait(5)
    second_thread = threading.Thread(
        target=run_renewal, args=(renewals[1]["id"], "second"), daemon=True,
    )
    second_thread.start()
    time.sleep(0.5)
    release_first.set()
    first_thread.join(15)
    second_thread.join(15)
    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert results["first"]["ok"] is True
    assert results["second"]["ok"] is True
    assert len(upsert_calls) == 2

    base = datetime.fromisoformat(first_expiry.replace("Z", "+00:00"))
    expected = add_duration(add_duration(base, 1, "month"), 1, "month")
    final = datetime.fromisoformat(
        db.get_key(key_id)["expiry_at"].replace("Z", "+00:00")
    )
    assert abs((final - expected).total_seconds()) <= 3
    assert db.get_key(key_id)["renewal_lock_until"] is None


def test_provisioning_hour_duration(app, panel):
    state, port = panel
    user, _ = db.create_user("hours@test.local", "hash", "Часы")
    host_id = db.create_host("Hours host", f"http://127.0.0.1:{port}", "secret-token", "1,2")
    plan_id = db.create_plan(
        host_id, "3 часа", 1, 30, duration_value=3, duration_unit="hour",
    )
    order = db.create_order(
        user_id=user["id"], kind="purchase", amount=30, discount=0, total=30,
        plan_id=plan_id, host_id=host_id, months=1,
        duration_value=3, duration_unit="hour",
        payment_method="manual", status="paid", payment_id="manual:hours",
    )
    result = provisioning.fulfill_order(order["id"], method="manual")
    assert result["ok"] is True
    key = db.get_key(result["key_id"])
    expiry = datetime.fromisoformat(str(key["expiry_at"]).replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    seconds = (expiry - now).total_seconds()
    assert 3 * 3600 - 120 <= seconds <= 3 * 3600 + 120
    assert key["time_left"].endswith("ч")


def test_pending_activation_and_plan_limits(app, panel):
    state, port = panel
    user, _ = db.create_user("pending@test.local", "hash", "Pending")
    host_id = db.create_host(
        "Pending host", f"http://127.0.0.1:{port}", "secret-token", "1,2",
        subscription_base="https://sub.test/sub/{token}",
    )
    plan_id = db.create_plan(
        host_id, "1 месяц", 1, 40, device_limit=2, traffic_limit_gb=10,
        start_on_first_use=1,
    )
    order = db.create_order(
        user_id=user["id"], kind="purchase", amount=40, discount=0, total=40,
        plan_id=plan_id, host_id=host_id, months=1, payment_method="manual",
        status="paid", payment_id="manual:pending",
    )
    result = provisioning.provision_purchase(order)
    assert result["ok"] is True
    key = db.get_key(result["key_id"])
    assert key["is_pending"] is True
    client = state.clients[key["email"]]
    assert client["limitIp"] == 2
    assert client["totalGB"] == 10 * 1024 ** 3

    client["up"] = 100
    client["down"] = 200
    assert provisioning.activate_pending_key(key) is True
    activated = db.get_key(key["id"])
    assert activated["is_pending"] is False
    assert activated["expiry_at"] > activated["created_at"]
