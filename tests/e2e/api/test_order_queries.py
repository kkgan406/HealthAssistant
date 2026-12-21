from datetime import UTC, datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from healthassist.orders import order_items, orders, products

ORDERS = "/api/v1/orders"
CONSENT = "/api/v1/consents/order_personalization"


@pytest.fixture
def purchase_data(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                products.insert(),
                [
                    {
                        "product_id": UUID(int=1),
                        "name": "合成%Alpha",
                        "specification": "演示",
                    },
                    {
                        "product_id": UUID(int=2),
                        "name": "合成_Beta",
                        "specification": "演示",
                    },
                    {
                        "product_id": UUID(int=3),
                        "name": "合成普通",
                        "specification": "演示",
                    },
                ],
            )
            connection.execute(
                orders.insert(),
                [
                    {
                        "order_id": UUID(int=11),
                        "user_id": UUID(int=1),
                        "status": "completed",
                        "purchased_at": datetime(2026, 2, 28, 16, tzinfo=UTC),
                    },
                    {
                        "order_id": UUID(int=12),
                        "user_id": UUID(int=1),
                        "status": "pending",
                        "purchased_at": datetime(2026, 3, 1, 16, tzinfo=UTC),
                    },
                    {
                        "order_id": UUID(int=13),
                        "user_id": UUID(int=2),
                        "status": "completed",
                        "purchased_at": datetime(2026, 3, 1, 12, tzinfo=UTC),
                    },
                ],
            )
            connection.execute(
                order_items.insert(),
                [
                    {
                        "item_id": UUID(int=item_id),
                        "order_id": UUID(int=order_id),
                        "product_id": UUID(int=product_id),
                    }
                    for item_id, order_id, product_id in (
                        (21, 11, 1),
                        (22, 11, 2),
                        (23, 12, 3),
                        (24, 13, 1),
                    )
                ],
            )
    finally:
        engine.dispose()


def test_local_date_filter_and_cursor_keep_exact_order_and_ownership(
    client: TestClient,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
    purchase_data: None,
) -> None:
    """FR-05 / T13, T27 and T28."""
    params = {
        "period": "custom",
        "timezone": "Asia/Shanghai",
        "date_from": "2026-03-01",
        "date_to": "2026-03-01",
        "limit": 1,
    }
    for headers in (auth_a, auth_b):
        assert (
            client.put(
                CONSENT, headers=headers, json={"granted": True, "expected_version": 0}
            ).status_code
            == 200
        )

    first = client.get(ORDERS, headers=auth_a, params=params)
    assert first.status_code == 200
    assert [item["product_name"] for item in first.json()["items"]] == ["合成%Alpha"]
    cursor = first.json()["next_cursor"]
    following = {**params, "cursor": cursor}
    second = client.get(ORDERS, headers=auth_a, params=following)
    assert [item["product_name"] for item in second.json()["items"]] == ["合成_Beta"]
    assert "next_cursor" not in second.json()
    assert client.get(ORDERS, headers=auth_b, params=following).status_code == 422
    assert (
        client.get(
            ORDERS, headers=auth_a, params={**following, "product": "Beta"}
        ).status_code
        == 422
    )
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": False, "expected_version": 1}
        ).status_code
        == 200
    )
    assert client.get(ORDERS, headers=auth_a, params=following).status_code == 403


def test_order_filters_are_literal_and_only_allow_supported_parameters(
    client: TestClient, auth_a: dict[str, str], purchase_data: None
) -> None:
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    params = {"period": "custom", "date_from": "2026-02-28", "date_to": "2026-03-01"}
    for term, expected in (("%aLp", "合成%Alpha"), ("_", "合成_Beta")):
        found = client.get(ORDERS, headers=auth_a, params={**params, "product": term})
        assert found.status_code == 200
        assert [item["product_name"] for item in found.json()["items"]] == [expected]
    pending = client.get(ORDERS, headers=auth_a, params={**params, "status": "pending"})
    assert [item["product_name"] for item in pending.json()["items"]] == ["合成普通"]
    for invalid in (
        {"user_id": "other"},
        {"cursor": "invalid"},
        {"limit": 51},
        {"timezone": "Unknown/Zone"},
    ):
        response = client.get(ORDERS, headers=auth_a, params=invalid)
        assert response.status_code == 422
