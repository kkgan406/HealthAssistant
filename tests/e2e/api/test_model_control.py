import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from healthassist import model_control, orders_api
from healthassist.identity import DemoIdentity
from healthassist.knowledge import (
    Audience,
    ChunkDraft,
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.knowledge_semantic import (
    EMBEDDING_DIMENSIONS,
    SemanticRetriever,
    index_document,
)
from healthassist.main import create_app
from healthassist.seed_orders import seed_demo_orders

CONTROL = "/api/v1/admin/model-control"
ANSWER = "/api/v1/knowledge/answer"
ORDERS = "/api/v1/orders"
ORDER_QUERY = f"{ORDERS}/query"
QUERY = {"query": "什么是合成资料？"}
NATURAL = {"question": "我最近买过什么？"}
OPERATOR = UUID(int=802)
ModelApp = tuple[Callable[[], FastAPI], dict[str, str], tuple[Mock, Mock, Mock, Mock]]


@pytest.fixture
def model_app(database_url: str, auth_a: dict[str, str]) -> ModelApp:
    actor_token = uuid4().hex
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
            OPERATOR: actor_token,
        }
    )
    embedder, reranker, selector, planner = Mock(), Mock(), Mock(), Mock()
    embedder.model_id = "synthetic-switch-embedder"
    embedder.embed.side_effect = lambda texts: [
        [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1) for _ in texts
    ]
    reranker.score.side_effect = lambda query, passages: [0.9] * len(passages)
    selector.select.side_effect = lambda question, candidates: json.dumps(
        {"outcome": "answer", "evidence_ids": [str(candidates[0].evidence_id)]}
    )
    planner.propose.return_value = '{"outcome":"query","filters":{"period":"recent"}}'
    now = datetime.now(UTC)
    engine = create_engine(database_url)
    try:
        seed_demo_orders(engine, now)
        document = import_draft(
            engine,
            KnowledgeDraft(
                source_key="model-control-demo",
                version="v1",
                title="合成资料",
                source="内部合成资料",
                audience=Audience.GENERAL,
                effective_at=now - timedelta(days=1),
                chunks=[
                    ChunkDraft(section="演示", content="合成资料用于本机开关验证。")
                ],
            ),
        )
        change_status(engine, document, PublicationStatus.REVIEWED, now)
        index_document(engine, document, embedder)
        change_status(engine, document, PublicationStatus.PUBLISHED, now)
    finally:
        engine.dispose()
    embedder.reset_mock()
    message_key = Fernet.generate_key()

    def build_app() -> FastAPI:
        return create_app(
            database_url=database_url,
            order_database_url=database_url,
            identity=identity,
            operations_admins={OPERATOR},
            message_key=message_key,
            order_planner=planner,
            order_clock=lambda: now,
            knowledge_semantic=SemanticRetriever(embedder, reranker),
            evidence_selector=selector,
        )

    return (
        build_app,
        {"Authorization": f"Bearer {actor_token}"},
        (embedder, reranker, selector, planner),
    )


def set_control(
    client: TestClient, auth: dict[str, str], enabled: bool, version: int
) -> Response:
    return client.put(
        CONTROL, headers=auth, json={"enabled": enabled, "expected_version": version}
    )


def test_operator_control_is_shared_and_shutdown_keeps_local_features(
    model_app: ModelApp,
    auth_a: dict[str, str],
) -> None:
    """FR-02, FR-05, FR-09 / T06, T26."""
    app_factory, operator, models = model_app
    embedder, reranker, selector, planner = models
    with (
        TestClient(app_factory()) as client,
        TestClient(app_factory()) as other_instance,
    ):
        assert client.get(CONTROL).status_code == 401
        assert set_control(client, auth_a, False, 0).status_code == 403
        assert client.get(CONTROL, headers=operator).json() == {
            "enabled": True,
            "version": 0,
        }
        client.put(
            "/api/v1/consents/order_personalization",
            headers=auth_a,
            json={
                "granted": True,
                "expected_version": 0,
            },
        ).raise_for_status()
        assert client.post(ANSWER, json=QUERY).json()["answer_mode"] == "model_selected"
        assert client.post(ORDER_QUERY, headers=auth_a, json=NATURAL).status_code == 200
        for model in models:
            model.reset_mock()
        stopped = set_control(client, operator, False, 0).raise_for_status()
        assert stopped.headers["Cache-Control"] == "no-store"
        assert stopped.json() == {"enabled": False, "version": 1}
        assert set_control(client, operator, False, 0).json() == stopped.json()
        assert set_control(client, operator, True, 0).status_code == 409
        for path, text in ((ANSWER, "query"), (ORDER_QUERY, "question")):
            urgent = other_instance.post(path, json={text: "胸痛、呼吸困难"})
            assert urgent.json()["status"] == "urgent_navigation"
        local = other_instance.post(ANSWER, json=QUERY).raise_for_status().json()
        assert local["retrieval_mode"] == "lexical"
        assert local["answer_mode"] == "extractive"
        assert local["status"] == "degraded" and local["model_policy"] == "bypassed"
        assert local["evidence"][0]["content"] == "合成资料用于本机开关验证。"
        assert (
            other_instance.post(ORDER_QUERY, headers=auth_a, json=NATURAL).status_code
            == 503
        )
        assert (
            other_instance.get(ORDERS, headers=auth_a)
            .raise_for_status()
            .json()["items"]
        )
        thread = (
            other_instance.post("/api/v1/conversations", headers=auth_a)
            .raise_for_status()
            .json()["thread_id"]
        )
        compound = (
            other_instance.post(
                f"/api/v1/conversations/{thread}/messages",
                headers=auth_a,
                json={"message": "什么是合成资料？我最近买过什么？"},
            )
            .raise_for_status()
            .json()
        )
        assert [
            branch["result"]["status"] for branch in compound["lookup"]["branches"]
        ] == [
            "degraded",
            "unavailable",
        ]
        embedder.embed.assert_not_called()
        reranker.score.assert_not_called()
        selector.select.assert_not_called()
        planner.propose.assert_not_called()
    with TestClient(app_factory()) as restarted:
        assert restarted.get(CONTROL, headers=operator).json() == stopped.json()
        assert set_control(restarted, operator, True, 1).json() == {
            "enabled": True,
            "version": 2,
        }
        assert (
            restarted.post(ANSWER, json=QUERY).json()["answer_mode"] == "model_selected"
        )
        events = (
            restarted.get(f"{CONTROL}/events", headers=operator)
            .raise_for_status()
            .json()
        )
        assert [
            (event["enabled"], event["version"], event["actor_id"])
            for event in events["items"]
        ] == [
            (True, 2, str(OPERATOR)),
            (False, 1, str(OPERATOR)),
        ]


def test_stopped_then_resumed_model_discards_in_flight_embedding(
    model_app: ModelApp,
) -> None:
    """FR-02, FR-09 / T26."""
    app_factory, operator, (embedder, reranker, selector, _) = model_app
    started, release = Event(), Event()
    embed = embedder.embed.side_effect

    def blocked(texts: list[str]) -> list[list[float]]:
        started.set()
        assert release.wait(timeout=4)
        return embed(texts)

    embedder.embed.side_effect = blocked
    with TestClient(app_factory()) as client, ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, ANSWER, json=QUERY)
        try:
            assert started.wait(timeout=4)
            set_control(client, operator, False, 0).raise_for_status()
            set_control(client, operator, True, 1).raise_for_status()
        finally:
            release.set()
        result = pending.result(timeout=5).raise_for_status().json()
    assert result["retrieval_mode"] == "lexical"
    assert result["model_policy"] == "bypassed"
    reranker.score.assert_not_called()
    selector.select.assert_not_called()


def test_in_flight_order_plan_is_not_executed_after_models_are_stopped(
    model_app: ModelApp,
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-05, FR-09 / T26."""
    app_factory, operator, (_, _, _, planner) = model_app
    started, release = Event(), Event()
    raw_plan = planner.propose.return_value

    def blocked(*args) -> str:
        started.set()
        assert release.wait(timeout=4)
        return raw_plan

    planner.propose.side_effect = blocked
    read = Mock(side_effect=AssertionError("stale plan must never execute SQL"))
    monkeypatch.setattr(orders_api, "read_order_page", read)
    with TestClient(app_factory()) as client, ThreadPoolExecutor(max_workers=1) as pool:
        client.put(
            "/api/v1/consents/order_personalization",
            headers=auth_a,
            json={
                "granted": True,
                "expected_version": 0,
            },
        ).raise_for_status()
        pending = pool.submit(client.post, ORDER_QUERY, headers=auth_a, json=NATURAL)
        try:
            assert started.wait(timeout=4)
            set_control(client, operator, False, 0).raise_for_status()
        finally:
            release.set()
        assert pending.result(timeout=5).status_code == 503
    read.assert_not_called()


def test_unavailable_control_fails_closed_but_urgent_navigation_skips_it(
    model_app: ModelApp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-02, FR-09 / T06, T26."""
    app_factory, operator, (embedder, reranker, selector, _) = model_app
    unavailable = Mock(
        side_effect=OperationalError(
            None, None, RuntimeError("synthetic control fault")
        )
    )
    monkeypatch.setattr(model_control.ModelControl, "state", unavailable)
    with TestClient(app_factory()) as client:
        urgent = client.post(ANSWER, json={"query": "胸痛、呼吸困难"})
        assert urgent.json()["status"] == "urgent_navigation"
        unavailable.assert_not_called()
        assert client.get(CONTROL, headers=operator).status_code == 503
        result = client.post(ANSWER, json=QUERY).raise_for_status().json()
        assert result["model_policy"] == "bypassed"
        assert result["retrieval_mode"] == "lexical"
    embedder.embed.assert_not_called()
    reranker.score.assert_not_called()
    selector.select.assert_not_called()


def test_control_change_rolls_back_when_audit_cannot_be_written(
    model_app: ModelApp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-09 / T23."""
    app_factory, operator, _ = model_app
    fault = OperationalError(None, None, RuntimeError("synthetic audit fault"))
    with TestClient(app_factory()) as client:
        with monkeypatch.context() as patch:
            patch.setattr(model_control, "insert", Mock(side_effect=fault))
            assert set_control(client, operator, False, 0).status_code == 503
        assert client.get(CONTROL, headers=operator).json() == {
            "enabled": True,
            "version": 0,
        }
        assert client.get(f"{CONTROL}/events", headers=operator).json()["items"] == []
        assert set_control(client, operator, False, 0).json() == {
            "enabled": False,
            "version": 1,
        }
