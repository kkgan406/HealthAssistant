from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Event
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from healthassist import orders_api
from healthassist.identity import DemoIdentity
from healthassist.main import create_app
from healthassist.order_planner import OrderPlannerTimeout
from healthassist.seed_orders import seed_demo_orders

QUERY = "/api/v1/orders/query"
CONSENT = "/api/v1/consents/order_personalization"
GRANTED = {"granted": True, "expected_version": 0}
QUESTION = {"question": "我最近买过合成商品 A 吗？", "timezone": "Asia/Shanghai"}


class DemoPlanner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, date]] = []
        self.output = (
            '{"outcome":"query","filters":{"period":"recent","product":"商品 A"}}'
        )

    def propose(self, question: str, local_date: date) -> str:
        self.calls.append((question, local_date))
        return self.output


@pytest.fixture
def planner() -> DemoPlanner:
    return DemoPlanner()


@pytest.fixture
def model_client(
    database_url: str,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
    planner: DemoPlanner,
) -> Iterator[TestClient]:
    engine = create_engine(database_url)
    try:
        seed_demo_orders(engine, datetime.now(UTC))
    finally:
        engine.dispose()
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
            UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
        }
    )
    app = create_app(
        database_url=database_url,
        identity=identity,
        order_database_url=database_url,
        order_planner=planner,
    )
    with TestClient(app) as client:
        yield client


def test_natural_language_orders_respect_ownership_and_share_filters(
    model_client: TestClient,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
    planner: DemoPlanner,
) -> None:
    """FR-05 / UC-03, T07 and T13."""
    assert model_client.post(QUERY, headers=auth_a, json=QUESTION).status_code == 403
    assert not planner.calls
    for headers in (auth_a, auth_b):
        assert (
            model_client.put(CONSENT, headers=headers, json=GRANTED).status_code == 200
        )
    result = model_client.post(QUERY, headers=auth_a, json=QUESTION)
    assert result.status_code == 200
    payload = result.json()
    assert payload["status"] == "completed"
    assert payload["filters"]["timezone"] == "Asia/Shanghai"
    assert [item["product_name"] for item in payload["items"]] == ["合成商品 A"]
    assert (
        model_client.get(
            "/api/v1/orders", headers=auth_a, params=payload["filters"]
        ).json()["items"]
        == payload["items"]
    )
    other_user = model_client.post(QUERY, headers=auth_b, json=QUESTION)
    assert other_user.json()["status"] == "empty"
    assert other_user.json()["items"] == []


def test_invalid_model_output_and_clarification_never_execute_sql(
    model_client: TestClient,
    auth_a: dict[str, str],
    planner: DemoPlanner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert model_client.put(CONSENT, headers=auth_a, json=GRANTED).status_code == 200
    monkeypatch.setattr(
        orders_api,
        "read_order_page",
        lambda *args: pytest.fail("SQL must not be called"),
    )
    planner.output = '{"outcome":"query","filters":{"period":"custom"}}'
    assert model_client.post(QUERY, headers=auth_a, json=QUESTION).status_code == 502
    planner.output = (
        '{"outcome":"query","filters":{"period":"recent","user_id":"other"}}'
    )
    assert model_client.post(QUERY, headers=auth_a, json=QUESTION).status_code == 502
    planner.output = '{"outcome":"needs_clarification","filters":null}'
    assert (
        model_client.post(QUERY, headers=auth_a, json=QUESTION).json()["status"]
        == "needs_clarification"
    )
    planner.output = '{"outcome":"unsupported","filters":null}'
    assert (
        model_client.post(QUERY, headers=auth_a, json=QUESTION).json()["status"]
        == "unsupported"
    )


def test_urgent_or_timeout_paths_keep_model_errors_private(
    model_client: TestClient,
    auth_a: dict[str, str],
    planner: DemoPlanner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    urgent = model_client.post(QUERY, json={"question": "胸痛、呼吸困难"})
    assert urgent.json()["status"] == "urgent_navigation"
    assert not planner.calls

    def timeout(question: str, local_date: date) -> str:
        raise OrderPlannerTimeout("synthetic-provider-timeout")

    monkeypatch.setattr(planner, "propose", timeout)
    assert model_client.put(CONSENT, headers=auth_a, json=GRANTED).status_code == 200
    failed = model_client.post(QUERY, headers=auth_a, json=QUESTION)
    assert failed.status_code == 504
    assert "synthetic-provider-timeout" not in failed.text


def test_revocation_during_planning_prevents_order_read(
    model_client: TestClient,
    auth_a: dict[str, str],
    planner: DemoPlanner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert model_client.put(CONSENT, headers=auth_a, json=GRANTED).status_code == 200
    started, resume = Event(), Event()

    def wait_for_withdrawal(question: str, local_date: date) -> str:
        started.set()
        assert resume.wait(timeout=5)
        return planner.output

    monkeypatch.setattr(planner, "propose", wait_for_withdrawal)
    monkeypatch.setattr(
        orders_api,
        "read_order_page",
        lambda *args: pytest.fail("SQL must not be called"),
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(
            model_client.post, QUERY, headers=auth_a, json=QUESTION
        )
        try:
            assert started.wait(timeout=5)
            revoke = {"granted": False, "expected_version": 1}
            assert (
                model_client.put(CONSENT, headers=auth_a, json=revoke).status_code
                == 200
            )
        finally:
            resume.set()
        assert pending.result(timeout=5).status_code == 403


def test_unconfigured_planner_leaves_structured_orders_available(
    client: TestClient, auth_a: dict[str, str]
) -> None:
    assert client.put(CONSENT, headers=auth_a, json=GRANTED).status_code == 200
    assert client.post(QUERY, headers=auth_a, json=QUESTION).status_code == 503
    assert client.get("/api/v1/orders", headers=auth_a).json() == {"items": []}
