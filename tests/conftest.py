from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path

# Переменные окружения должны быть заданы до импорта shopweb.
_TEST_DATA = Path(tempfile.mkdtemp(prefix="shopweb-tests-"))
os.environ["SHOP_SECRET_KEY"] = "test-secret-key-0123456789abcdef"
os.environ["SHOP_DATA_DIR"] = str(_TEST_DATA)
os.environ["SHOP_PUBLIC_URL"] = "https://shop.test"
os.environ["SHOP_BEHIND_PROXY"] = "true"
os.environ["SHOP_CLEANUP_ENABLED"] = "0"

import pytest  # noqa: E402

from shopweb import create_app, db  # noqa: E402


def _reset_db() -> None:
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(db.DB_PATH) + suffix)
        if path.exists():
            try:
                path.unlink()
            except PermissionError:
                pass
    db.init_db()


@pytest.fixture()
def app():
    _reset_db()
    from shopweb import auth

    auth._hits.clear()
    application = create_app()
    application.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return application


@pytest.fixture(autouse=True)
def _drain_fulfillment_queue():
    yield
    from shopweb import provisioning

    provisioning.wait_for_fulfillment_idle(timeout=10)


def wait_for_order(order_id: int, timeout: float = 8.0) -> dict:
    """Ждёт завершения фоновой выдачи заказа в тестах."""
    deadline = time.monotonic() + timeout
    while True:
        order = db.get_order(order_id)
        if order and order["status"] in {"completed", "failed", "cancelled"}:
            return order
        if time.monotonic() >= deadline:
            return order or {}
        time.sleep(0.02)


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def host_with_plan():
    host_id = db.create_host(
        "Test Host",
        "https://127.0.0.1:2053",
        "test-token",
        "1",
        subscription_base="https://sub.test/sub/{token}",
        server_label="Нидерланды",
        flag="🇳🇱",
    )
    plan_id = db.create_plan(host_id, "1 месяц", 1, 299.0, 399.0, "До 5 устройств\nБез лимитов")
    return host_id, plan_id


def register(client, email="user@test.local", password="StrongPass1", name="Тест", username=""):
    username = username or email.split("@")[0].replace(".", "_")
    return client.post(
        "/register",
        data={
            "username": username,
            "name": name,
            "email": email,
            "password": password,
            "password2": password,
            "terms": "on",
        },
        follow_redirects=True,
    )


def login(client, email="user@test.local", password="StrongPass1"):
    return client.post(
        "/login",
        data={"login": email, "password": password},
        follow_redirects=True,
    )


def checkout_token(client, plan_id: int, key_id: int | None = None) -> str:
    url = f"/account/checkout/{plan_id}"
    if key_id:
        url += f"?key_id={key_id}"
    page = client.get(url).get_data(as_text=True)
    match = re.search(r'name="checkout_token" value="([^"]+)"', page)
    assert match, "checkout token missing"
    return match.group(1)
