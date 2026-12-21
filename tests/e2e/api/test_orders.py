from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import OperationalError

from healthassist import orders_api
from healthassist.orders import OrderPage, create_order_engine
from healthassist.orders_query import OrderPlan
from healthassist.seed_orders import seed_demo_orders

ORDERS = "/api/v1/orders"
CONSENT = "/api/v1/consents/order_personalization"
GRANT = {"granted": True, "expected_version": 0}


def test_two_users_only_receive_their_own_orders_until_withdrawal(
    client: TestClient,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
    database_url: str,
) -> None:
    """FR-01, FR-05 / T13 and T27."""
    engine = create_engine(database_url)
    try:
        now = datetime.now(UTC)
        seed_demo_orders(engine, now)
        seed_demo_orders(engine, now)
    finally:
        engine.dispose()

    assert client.get(ORDERS).status_code == 401
    assert client.get(ORDERS, headers=auth_a).status_code == 403
    profile = "/api/v1/consents/long_term_profile"
    assert client.put(profile, headers=auth_a, json=GRANT).status_code == 200
    assert client.get(ORDERS, headers=auth_a).status_code == 403
    for headers in (auth_a, auth_b):
        assert client.put(CONSENT, headers=headers, json=GRANT).status_code == 200

    response_a = client.get(ORDERS, headers={**auth_a, "X-User-ID": "2"})
    response_b = client.get(ORDERS, headers=auth_b)
    assert response_a.status_code == response_b.status_code == 200
    assert response_a.headers["Cache-Control"] == "no-store"
    items_a, items_b = response_a.json()["items"], response_b.json()["items"]
    assert len(items_a) == len(items_b) == 1
    assert items_a[0]["product_name"] == "合成商品 A"
    assert items_b[0]["product_name"] == "合成商品 B"
    assert items_a[0]["order_id"] != items_b[0]["order_id"]
    assert items_a[0]["status"] == "completed"
    assert datetime.fromisoformat(items_a[0]["purchased_at"]).tzinfo is not None
    assert "user_id" not in items_a[0]

    revoke = {"granted": False, "expected_version": 1}
    assert client.put(CONSENT, headers=auth_a, json=revoke).status_code == 200
    denied = client.get(ORDERS, headers=auth_a)
    assert denied.status_code == 403
    assert "合成商品" not in denied.text
    assert client.get(ORDERS, headers=auth_b).json()["items"] == items_b


def test_empty_and_database_failure_remain_distinct(
    client: TestClient, auth_a: dict[str, str], database_url: str
) -> None:
    assert client.put(CONSENT, headers=auth_a, json=GRANT).status_code == 200
    empty = client.get(ORDERS, headers=auth_a)
    assert empty.status_code == 200
    assert empty.json() == {"items": []}
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE order_items RENAME TO order_items_unavailable"
            )
        failed = client.get(ORDERS, headers=auth_a)
        assert failed.status_code == 503
        assert "order_items" not in failed.text
    finally:
        engine.dispose()


def test_order_engine_is_read_only(database_url: str) -> None:
    engine = create_order_engine(database_url)
    try:
        with engine.begin() as connection:
            assert connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).scalar()
            with pytest.raises(OperationalError, match="readonly"):
                connection.exec_driver_sql(
                    "UPDATE alembic_version SET version_num = version_num"
                )
    finally:
        engine.dispose()


def test_withdrawal_during_query_discards_fetched_orders(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    auth_a: dict[str, str],
    database_url: str,
) -> None:
    engine = create_engine(database_url)
    try:
        seed_demo_orders(engine, datetime.now(UTC))
    finally:
        engine.dispose()
    assert client.put(CONSENT, headers=auth_a, json=GRANT).status_code == 200

    fetched = Event()
    resume = Event()
    real_read = orders_api.read_order_page

    def pause_after_read(engine: Engine, user_id: UUID, plan: OrderPlan) -> OrderPage:
        page = real_read(engine, user_id, plan)
        fetched.set()
        assert resume.wait(timeout=5)
        return page

    monkeypatch.setattr(orders_api, "read_order_page", pause_after_read)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(client.get, ORDERS, headers=auth_a)
        try:
            assert fetched.wait(timeout=5)
            revoke = {"granted": False, "expected_version": 1}
            assert client.put(CONSENT, headers=auth_a, json=revoke).status_code == 200
        finally:
            resume.set()
        response = pending.result(timeout=5)
    assert response.status_code == 403
    assert "合成商品" not in response.text
