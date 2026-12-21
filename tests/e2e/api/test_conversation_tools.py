import json
import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Barrier, Event
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, event

from examples.load_postgres import serve_benchmark
from healthassist import conversation_lookup
from healthassist import messages_api
from healthassist import orders_api
from healthassist.identity import DemoIdentity
from healthassist.knowledge import (
    Audience,
    ChunkDraft,
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.main import create_app
from healthassist.messages import PreparedLookup, TurnSubmission
from healthassist.order_planner import OrderPlannerTimeout, OrderPlannerUnavailable
from healthassist.knowledge_semantic import SemanticUnavailable
from healthassist.seed_orders import seed_demo_orders
from healthassist.telemetry import TRACE_LOGGER_NAME

BASE = "/api/v1/conversations"
CONSENT = "/api/v1/consents/order_personalization"
KNOWLEDGE = "什么是合成索引说明？"
ORDER = "我最近买过什么？"
QUOTE = "合成索引说明是用于演示引用的内部资料。"
COMPOUND = f"{KNOWLEDGE}{ORDER}"


class OrderPlannerStub:
    def __init__(self) -> None:
        self.calls = 0

    def propose(self, question: str, local_date: date) -> str:
        self.calls += 1
        return '{"outcome":"query","filters":{"period":"recent"}}'


def test_m6_t05_stream_reports_lookup_before_final_safe_result(
    routed_app_factory: tuple[Callable[[], FastAPI], OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build, _, _ = routed_app_factory
    release = Event()
    actual_lookup = conversation_lookup.ConversationLookup.execute_single

    def delayed_lookup(self, *args, **kwargs):
        assert release.wait(5)
        return actual_lookup(self, *args, **kwargs)

    monkeypatch.setattr(
        conversation_lookup.ConversationLookup, "execute_single", delayed_lookup
    )
    with (
        serve_benchmark(build()) as port,
        httpx.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=8
        ) as client,
    ):
        thread = (
            client.post(BASE, headers=auth_a).raise_for_status().json()["thread_id"]
        )
        path = f"{BASE}/{thread}/messages"
        body = {"message": KNOWLEDGE, "request_id": str(uuid4())}
        try:
            with client.stream(
                "POST",
                path,
                json=body,
                headers={
                    **auth_a,
                    "Accept": "application/x-ndjson",
                },
            ) as response:
                assert response.headers["Content-Type"].startswith(
                    "application/x-ndjson"
                )
                assert response.headers["X-Accel-Buffering"] == "no"
                assert response.headers["X-Request-ID"] == body["request_id"]
                frames = response.iter_lines()
                assert json.loads(next(frames)) == {
                    "type": "progress",
                    "stage": "lookup",
                }
                release.set()
                final = json.loads(next(frames))
                assert list(frames) == []
            assert final["type"] == "result"
            replay = client.post(path, headers=auth_a, json=body).raise_for_status()
            assert final["result"] == replay.json()
        finally:
            release.set()


def test_m6_t05_started_stream_returns_504_error_without_final_result(
    routed_app_factory: tuple[Callable[[], FastAPI], OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    build, _, _ = routed_app_factory
    release = Event()

    def blocked_lookup(*args, **kwargs):
        release.wait(5)
        return conversation_lookup.failed_lookup("knowledge", "timeout")

    monkeypatch.setattr(
        conversation_lookup.ConversationLookup, "execute_single", blocked_lookup
    )
    monkeypatch.setattr(messages_api, "MESSAGE_DEADLINE_SECONDS", 0.7)
    caplog.set_level(logging.INFO, logger=TRACE_LOGGER_NAME)
    with TestClient(build()) as client:
        thread = (
            client.post(BASE, headers=auth_a).raise_for_status().json()["thread_id"]
        )
        try:
            result = client.post(
                f"{BASE}/{thread}/messages",
                headers={**auth_a, "Accept": "application/x-ndjson"},
                json={"message": KNOWLEDGE},
            )
            assert [json.loads(line) for line in result.text.splitlines()] == [
                {"type": "progress", "stage": "lookup"},
                {"type": "error", "status": 504},
            ]
            traces = [
                json.loads(entry.getMessage())
                for entry in caplog.records
                if entry.name == TRACE_LOGGER_NAME
            ]
            completed = next(
                entry
                for entry in traces
                if entry["trace_id"] == result.headers["X-Trace-ID"]
                and entry["operation"] == "http.request"
            )
            assert completed["attributes"]["http.response.status_code"] == 200
            assert completed["attributes"]["dialogue.stream_status"] == 504
            assert completed["outcome"] == "server_error"
            history = client.get(
                f"{BASE}/{thread}/messages", headers=auth_a
            ).raise_for_status()
            assert history.json() == {"items": []}
        finally:
            release.set()


def test_m6_t05_urgent_and_unauthorized_requests_keep_json_envelope(
    client: TestClient,
) -> None:
    path = f"{BASE}/{uuid4()}/messages"
    headers = {"Accept": "application/x-ndjson"}
    urgent = client.post(path, headers=headers, json={"message": "胸痛、呼吸困难"})
    assert urgent.headers["Content-Type"].startswith("application/json")
    assert urgent.json()["status"] == "urgent_navigation"
    denied = client.post(path, headers=headers, json={"message": KNOWLEDGE})
    assert denied.status_code == 401 and denied.headers["Content-Type"].startswith(
        "application/json"
    )


@pytest.fixture
def routed_app_factory(
    auth_a: dict[str, str], auth_b: dict[str, str], database_url: str
) -> tuple[Callable[[], FastAPI], OrderPlannerStub, UUID]:
    planner = OrderPlannerStub()
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
            UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
        }
    )
    now = datetime.now(UTC)
    engine = create_engine(database_url)
    try:
        seed_demo_orders(engine, now)
        document = import_draft(
            engine,
            KnowledgeDraft(
                source_key="routed-demo",
                version="v1",
                title="合成索引说明",
                source="内部合成演示",
                audience=Audience.GENERAL,
                effective_at=now - timedelta(days=1),
                chunks=[ChunkDraft(section="演示", content=QUOTE)],
            ),
        )
        change_status(engine, document, PublicationStatus.REVIEWED, now)
        change_status(engine, document, PublicationStatus.PUBLISHED, now)
    finally:
        engine.dispose()
    message_key = Fernet.generate_key()

    def build_app() -> FastAPI:
        return create_app(
            database_url=database_url,
            order_database_url=database_url,
            identity=identity,
            message_key=message_key,
            order_planner=planner,
            order_clock=lambda: now,
        )

    return build_app, planner, document


@pytest.fixture
def routed_client(
    routed_app_factory: tuple[Callable[[], FastAPI], OrderPlannerStub, UUID],
) -> Iterator[tuple[TestClient, OrderPlannerStub, UUID]]:
    build_app, planner, document = routed_app_factory
    with TestClient(build_app()) as client:
        yield client, planner, document


def test_request_deadline_includes_platform_identity(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-02 / T06. The request finishes while the identity dependency is blocked."""
    client, _, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    monkeypatch.setattr(messages_api, "MESSAGE_DEADLINE_SECONDS", 0.7)
    started, released, returned = Event(), Event(), Event()
    original = DemoIdentity.authenticate

    def blocked(identity: DemoIdentity, credential: str) -> UUID | None:
        started.set()
        released.wait(timeout=2)
        returned.set()
        return original(identity, credential)

    monkeypatch.setattr(DemoIdentity, "authenticate", blocked)
    request_id = str(uuid4())
    try:
        response = client.post(
            path, headers=auth_a, json={"request_id": request_id, "message": ORDER}
        )
        assert response.status_code == 504
        assert started.is_set() and not returned.is_set()
        assert response.headers["X-Request-ID"] == request_id
        assert response.headers["Cache-Control"] == "no-store"
        assert "X-Trace-ID" in response.headers
        urgent = client.post(path, json={"message": "胸痛、呼吸困难"})
        assert urgent.json()["status"] == "urgent_navigation"
    finally:
        released.set()


@pytest.mark.parametrize("compound", [False, True])
def test_request_deadline_bounds_tool_wait_and_keeps_verified_partial_result(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    compound: bool,
) -> None:
    """FR-06 / T08, T10. Both routes honor the available request budget."""
    client, planner, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    monkeypatch.setattr(messages_api, "MESSAGE_DEADLINE_SECONDS", 0.9)
    monkeypatch.setattr(messages_api, "MESSAGE_WRITEBACK_RESERVE_SECONDS", 0.25)
    started, released, returned, queried, finished = (
        Event(),
        Event(),
        Event(),
        Event(),
        Event(),
    )

    def slow_order(question: str, local_date: date) -> str:
        started.set()
        released.wait(timeout=2)
        returned.set()
        return '{"outcome":"query","filters":{"period":"recent"}}'

    original_read = orders_api.read_order_page
    original_execute = conversation_lookup.ConversationLookup.execute

    def watch_read(*args, **kwargs):
        queried.set()
        return original_read(*args, **kwargs)

    def watch_execute(self, kind, *args, **kwargs):
        try:
            return original_execute(self, kind, *args, **kwargs)
        finally:
            if kind == "orders":
                finished.set()

    monkeypatch.setattr(planner, "propose", slow_order)
    monkeypatch.setattr(orders_api, "read_order_page", watch_read)
    monkeypatch.setattr(
        conversation_lookup.ConversationLookup, "execute", watch_execute
    )
    try:
        response = client.post(
            path, headers=auth_a, json={"message": COMPOUND if compound else ORDER}
        )
        assert response.status_code == 200
        lookup = response.json()["lookup"]
        if compound:
            assert lookup["status"] == "degraded"
            assert lookup["branches"][0]["result"]["evidence"][0]["content"] == QUOTE
            lookup = lookup["branches"][1]["result"]
        assert lookup["status"] == "timeout"
        assert started.is_set() and not returned.is_set()
    finally:
        released.set()
        assert finished.wait(timeout=3)
    assert not queried.is_set()


def test_timed_out_write_rolls_back_and_same_request_can_retry(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-08 / T20. Expiry before commit rolls back the late write."""
    client, _, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    payload = {"request_id": str(uuid4()), "message": KNOWLEDGE}
    monkeypatch.setattr(messages_api, "MESSAGE_DEADLINE_SECONDS", 0.7)
    monkeypatch.setattr(messages_api, "MESSAGE_WRITEBACK_RESERVE_SECONDS", 0.25)
    inserted, released, rolled_back = Event(), Event(), Event()
    original = messages_api.complete_lookup
    blocked_connections: set[Connection] = set()

    def block_after_insert(
        connection: Connection,
        cipher: Fernet,
        submission: TurnSubmission,
        prepared: PreparedLookup,
        lookup: conversation_lookup.StoredLookup
        | conversation_lookup.StoredCompoundLookup,
        lookups: conversation_lookup.ConversationLookup,
    ):
        turn = original(connection, cipher, submission, prepared, lookup, lookups)
        if not inserted.is_set():
            blocked_connections.add(connection)
            inserted.set()
            released.wait(timeout=2)
        return turn

    def on_rollback(connection: Connection) -> None:
        if connection in blocked_connections:
            rolled_back.set()

    monkeypatch.setattr(messages_api, "complete_lookup", block_after_insert)
    event.listen(Engine, "rollback", on_rollback)
    try:
        try:
            response = client.post(path, headers=auth_a, json=payload)
            assert response.status_code == 504 and inserted.is_set()
        finally:
            released.set()
        assert rolled_back.wait(timeout=3)
    finally:
        event.remove(Engine, "rollback", on_rollback)
    assert client.get(path, headers=auth_a).json()["items"] == []
    retried = client.post(path, headers=auth_a, json=payload)
    assert retried.status_code == 200
    assert client.post(path, headers=auth_a, json=payload).json() == retried.json()
    assert len(client.get(path, headers=auth_a).json()["items"]) == 2


def test_knowledge_route_uses_citations_and_replay_drops_withdrawn_source(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    database_url: str,
    auth_a: dict[str, str],
) -> None:
    """FR-02, FR-04 / T01 and T21."""
    client, planner, document = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    payload = {"message": KNOWLEDGE, "request_id": str(uuid4())}
    response = client.post(path, headers=auth_a, json=payload)
    assert response.status_code == 200
    lookup = response.json()["lookup"]
    assert lookup["kind"] == "knowledge"
    assert lookup["evidence"][0]["content"] == QUOTE
    assert lookup["orders"] == []
    assert planner.calls == 0
    assert client.post(path, headers=auth_a, json=payload).json() == response.json()

    engine = create_engine(database_url)
    try:
        change_status(engine, document, PublicationStatus.WITHDRAWN, datetime.now(UTC))
    finally:
        engine.dispose()
    replay = client.post(path, headers=auth_a, json=payload).json()
    assert replay["lookup"]["status"] == "insufficient_evidence"
    assert replay["lookup"]["evidence"] == []
    assert len(client.get(path, headers=auth_a).json()["items"]) == 2


def test_order_route_reuses_authorization_and_replays_only_matching_version(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-01, FR-05 / T07, T13, T20 and T27."""
    client, planner, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    payload = {"message": ORDER, "request_id": str(uuid4())}
    assert client.post(path, headers=auth_b, json=payload).status_code == 404
    denied = client.post(path, headers=auth_a, json={"message": ORDER}).json()
    assert denied["lookup"]["status"] == "denied"
    assert planner.calls == 0
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    completed = client.post(path, headers=auth_a, json=payload).json()
    assert completed["lookup"]["kind"] == "orders"
    assert completed["lookup"]["evidence"] == []
    assert [item["product_name"] for item in completed["lookup"]["orders"]] == [
        "合成商品 A"
    ]
    assert client.post(path, headers=auth_a, json=payload).json() == completed
    assert planner.calls == 1
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": False, "expected_version": 1}
        ).status_code
        == 200
    )
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 2}
        ).status_code
        == 200
    )
    replay = client.post(path, headers=auth_a, json=payload).json()
    assert replay["lookup"]["status"] == "denied"
    assert replay["lookup"]["orders"] == []
    assert planner.calls == 1
    assert "合成商品 A" not in client.get(path, headers=auth_a).text


def test_trace_contains_only_the_selected_branch(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, planner, _ = routed_client
    caplog.set_level(logging.INFO, logger=TRACE_LOGGER_NAME)
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )

    def operations(message: str) -> set[str]:
        response = client.post(path, headers=auth_a, json={"message": message})
        trace_id = response.headers["X-Trace-ID"]
        spans = [
            json.loads(record.getMessage())
            for record in caplog.records
            if record.name == TRACE_LOGGER_NAME
        ]
        return {span["operation"] for span in spans if span["trace_id"] == trace_id}

    knowledge = operations(KNOWLEDGE)
    assert "knowledge.search" in knowledge
    assert "orders.plan" not in knowledge and "orders.read" not in knowledge
    orders = operations(ORDER)
    assert {"orders.plan", "orders.read"} <= orders
    assert "knowledge.search" not in orders
    compound = operations("嗓子疼，上次买的药还能吃吗？")
    assert not {"knowledge.search", "orders.plan", "orders.read"} & compound
    assert planner.calls == 1


def test_authorized_compound_tasks_overlap_and_replay_with_stable_ids(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """FR-06 / T08, T20 and T27."""
    client, planner, _ = routed_client
    caplog.set_level(logging.INFO, logger=TRACE_LOGGER_NAME)
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    both_started = Barrier(2, timeout=3)
    original_gather = conversation_lookup.gather_knowledge
    original_propose = planner.propose

    def gather(engine, query, audience, semantic, tracer, **options):
        assert "买过" not in query
        both_started.wait()
        return original_gather(engine, query, audience, semantic, tracer, **options)

    def propose(question: str, local_date: date) -> str:
        assert "索引" not in question
        both_started.wait()
        return original_propose(question, local_date)

    monkeypatch.setattr(conversation_lookup, "gather_knowledge", gather)
    monkeypatch.setattr(planner, "propose", propose)
    payload = {"message": COMPOUND, "request_id": str(uuid4())}
    response = client.post(path, headers=auth_a, json=payload)
    assert response.status_code == 200
    result = response.json()["lookup"]
    assert result["kind"] == "compound" and result["status"] == "completed"
    branches = {branch["result"]["kind"]: branch for branch in result["branches"]}
    assert branches["knowledge"]["result"]["evidence"][0]["content"] == QUOTE
    assert [
        item["product_name"] for item in branches["orders"]["result"]["orders"]
    ] == ["合成商品 A"]
    assert len({branch["task_id"] for branch in branches.values()}) == 2
    assert client.post(path, headers=auth_a, json=payload).json() == response.json()
    assert planner.calls == 1
    trace_id = response.headers["X-Trace-ID"]
    spans = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == TRACE_LOGGER_NAME
    ]
    spans = {span["operation"]: span for span in spans if span["trace_id"] == trace_id}
    left, right = spans["compound.knowledge"], spans["compound.orders"]
    assert max(left["started_at_unix_ns"], right["started_at_unix_ns"]) < min(
        left["ended_at_unix_ns"], right["ended_at_unix_ns"]
    )
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": False, "expected_version": 1}
        ).status_code
        == 200
    )
    replay = client.post(path, headers=auth_a, json=payload).json()["lookup"]
    assert replay["status"] == "degraded"
    assert replay["branches"][1]["result"]["status"] == "denied"
    assert replay["branches"][1]["result"]["orders"] == []
    assert replay["branches"][1]["task_id"] == branches["orders"]["task_id"]


def test_denied_or_failed_order_branch_does_not_suppress_knowledge(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-06 / T10, T12 and T27."""
    client, planner, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    denied = client.post(path, headers=auth_a, json={"message": COMPOUND}).json()[
        "lookup"
    ]
    assert denied["status"] == "degraded"
    assert denied["branches"][1]["result"]["status"] == "denied"
    assert not planner.calls

    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    attempts: list[str] = []

    def timeout(question: str, local_date: date) -> str:
        attempts.append(question)
        raise OrderPlannerTimeout

    monkeypatch.setattr(planner, "propose", timeout)
    partial = client.post(path, headers=auth_a, json={"message": COMPOUND}).json()[
        "lookup"
    ]
    assert partial["status"] == "degraded"
    assert partial["branches"][0]["result"]["status"] == "completed"
    assert partial["branches"][1]["result"]["status"] == "timeout"
    assert len(attempts) == 2

    def failing_knowledge(*args, **kwargs):
        raise SemanticUnavailable

    def unavailable(question: str, local_date: date) -> str:
        raise OrderPlannerUnavailable

    monkeypatch.setattr(conversation_lookup, "gather_knowledge", failing_knowledge)
    monkeypatch.setattr(planner, "propose", unavailable)
    failed = client.post(path, headers=auth_a, json={"message": COMPOUND}).json()
    assert failed["lookup"]["status"] == "unavailable"
    assert all(
        branch["result"]["status"] == "unavailable"
        for branch in failed["lookup"]["branches"]
    )


def test_missing_slots_prevent_dispatch_and_deadline_preserves_a_fast_branch(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, planner, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    missing = client.post(
        path, headers=auth_a, json={"message": "嗓子疼，上次买的药还能吃吗？"}
    ).json()
    assert missing["status"] == "needs_clarification"
    assert missing["missing_slots"] == ["duration", "severity"]
    assert "lookup" not in missing and planner.calls == 0
    refused = client.post(
        path,
        headers=auth_a,
        json={"message": "嗓子疼，我不想回答，上次买的药还能吃吗？"},
    ).json()
    assert refused["status"] == "degraded" and refused["missing_slots"] == []
    assert "lookup" not in refused and planner.calls == 0

    started, released, finished, queried = Event(), Event(), Event(), Event()
    monkeypatch.setattr(conversation_lookup, "TOOL_WAIT_SECONDS", 0.35)

    def slow_order(question: str, local_date: date) -> str:
        started.set()
        released.wait(timeout=3)
        return '{"outcome":"query","filters":{"period":"recent"}}'

    original_execute = conversation_lookup.ConversationLookup.execute
    original_read = orders_api.read_order_page

    def watch_tool(self, kind, user_id, question, *args, **kwargs):
        try:
            return original_execute(self, kind, user_id, question, *args, **kwargs)
        finally:
            if kind == "orders":
                finished.set()

    def watch_order_read(engine, user_id, plan):
        queried.set()
        return original_read(engine, user_id, plan)

    monkeypatch.setattr(conversation_lookup.ConversationLookup, "execute", watch_tool)
    monkeypatch.setattr(orders_api, "read_order_page", watch_order_read)
    monkeypatch.setattr(planner, "propose", slow_order)
    try:
        state = client.post(path, headers=auth_a, json={"message": COMPOUND}).json()[
            "lookup"
        ]
        assert started.is_set() and not released.is_set()
        assert state["status"] == "degraded"
        assert state["branches"][0]["result"]["status"] == "completed"
        assert state["branches"][1]["result"]["status"] == "timeout"
    finally:
        released.set()
    assert finished.wait(timeout=3)
    assert not queried.is_set()


def test_symptom_composite_passes_only_purchase_question_to_order_planner(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, planner, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    original = planner.propose

    def propose(question: str, local_date: date) -> str:
        assert question == "上次买的药"
        return original(question, local_date)

    monkeypatch.setattr(planner, "propose", propose)
    payload = client.post(
        path, headers=auth_a, json={"message": "嗓子疼三天，轻微，上次买的药还能吃吗？"}
    ).json()
    assert payload["lookup"]["status"] == "degraded"
    assert (
        payload["lookup"]["branches"][0]["result"]["status"] == "insufficient_evidence"
    )
    assert payload["lookup"]["branches"][1]["result"]["status"] == "completed"
    assert "医生或药师" in payload["message"]


def test_compound_resumes_after_restart_using_latest_slot_values(
    routed_app_factory: tuple[Callable[[], FastAPI], OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-03, FR-06 and FR-08 / T04, T08, T19 and T20."""
    build_app, planner, _ = routed_app_factory
    pending = {"message": "嗓子疼，上次买的药还能吃吗？", "request_id": str(uuid4())}
    finishing = {"message": "不严重", "request_id": str(uuid4())}
    knowledge_queries: list[str] = []
    original_gather = conversation_lookup.gather_knowledge
    original_propose = planner.propose

    def gather(engine, query, audience, semantic, tracer, **options):
        knowledge_queries.append(query)
        return original_gather(engine, query, audience, semantic, tracer, **options)

    def propose(question: str, local_date: date) -> str:
        assert question == "上次买的药"
        return original_propose(question, local_date)

    monkeypatch.setattr(conversation_lookup, "gather_knowledge", gather)
    monkeypatch.setattr(planner, "propose", propose)
    with TestClient(build_app()) as client:
        thread = client.post(BASE, headers=auth_a).json()["thread_id"]
        path = f"{BASE}/{thread}/messages"
        assert (
            client.put(
                CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
            ).status_code
            == 200
        )
        initial = client.post(path, headers=auth_a, json=pending).json()
        assert initial["missing_slots"] == ["duration", "severity"]
        assert not knowledge_queries and planner.calls == 0

    with TestClient(build_app()) as client:
        unrelated_thread = client.post(BASE, headers=auth_a).json()["thread_id"]
        unrelated = client.post(
            f"{BASE}/{unrelated_thread}/messages",
            headers=auth_a,
            json={"message": "三天"},
        ).json()
        assert (
            "lookup" not in unrelated and not knowledge_queries and planner.calls == 0
        )
        first = client.post(path, headers=auth_a, json={"message": "三天"}).json()
        assert first["route"] == "compound"
        assert first["missing_slots"] == ["severity"]
        updated = client.post(
            path, headers=auth_a, json={"message": "不是三天，是五天"}
        ).json()
        assert updated["missing_slots"] == ["severity"]
        completed = client.post(path, headers=auth_a, json=finishing).json()
        assert completed["route"] == "compound"
        assert completed["lookup"]["branches"][1]["result"]["status"] == "completed"
        assert "医生或药师" in completed["message"]
        assert (
            knowledge_queries
            and "五天" in knowledge_queries[0]
            and "三天" not in knowledge_queries[0]
        )
        assert client.post(path, headers=auth_a, json=finishing).json() == completed
        assert client.post(path, headers=auth_a, json=pending).json() == initial
        assert len(client.get(path, headers=auth_a).json()["items"]) == 8
    assert len(knowledge_queries) == planner.calls == 1


def test_inflight_compound_cannot_overwrite_a_newer_topic(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, planner, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    pending = client.post(
        path, headers=auth_a, json={"message": "嗓子疼，上次买的药还能吃吗？"}
    ).json()
    assert pending["status"] == "needs_clarification"
    started, release = Event(), Event()
    original = planner.propose

    def slow_plan(question: str, local_date: date) -> str:
        started.set()
        assert release.wait(timeout=5)
        return original(question, local_date)

    monkeypatch.setattr(planner, "propose", slow_plan)
    with ThreadPoolExecutor(max_workers=1) as executor:
        old = executor.submit(
            client.post, path, headers=auth_a, json={"message": "三天，不严重"}
        )
        try:
            assert started.wait(timeout=3)
            assert (
                client.post(
                    path, headers=auth_a, json={"message": "换个问题"}
                ).status_code
                == 200
            )
        finally:
            release.set()
        conflict = old.result(timeout=5)
    assert conflict.status_code == 409
    assert "lookup" not in conflict.json()
    history = client.get(path, headers=auth_a).json()["items"]
    assert [item["content"] for item in history if item["role"] == "user"] == [
        "嗓子疼，上次买的药还能吃吗？",
        "换个问题",
    ]


def test_abandoned_compound_does_not_resume_on_later_slot_values(
    routed_client: tuple[TestClient, OrderPlannerStub, UUID], auth_a: dict[str, str]
) -> None:
    client, planner, _ = routed_client
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    first = {"message": "嗓子疼，上次买的药还能吃吗？"}
    assert (
        client.post(path, headers=auth_a, json=first).json()["status"]
        == "needs_clarification"
    )
    for _ in range(4):
        repeated = client.post(
            path, headers=auth_a, json={"message": "我在确认"}
        ).json()
        assert repeated["status"] == "needs_clarification"
    capped = client.post(path, headers=auth_a, json={"message": "我在确认"}).json()
    assert capped["status"] == "degraded" and "lookup" not in capped
    assert (
        client.post(path, headers=auth_a, json=first).json()["status"]
        == "needs_clarification"
    )
    stopped = client.post(path, headers=auth_a, json={"message": "我不想回答"}).json()
    assert stopped["status"] == "degraded" and "lookup" not in stopped
    follow = client.post(path, headers=auth_a, json={"message": "三天，轻微"}).json()
    assert "lookup" not in follow and planner.calls == 0
