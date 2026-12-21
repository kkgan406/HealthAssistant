from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from healthassist import knowledge_api
from healthassist.identity import DemoIdentity
from healthassist.knowledge_semantic import SemanticUnavailable
from healthassist.main import create_app

METRICS = "/api/v1/admin/metrics"
AUDIT = "/api/v1/admin/audit/knowledge"
KNOWLEDGE = "/api/v1/admin/knowledge"
REVIEWER = UUID(int=800)
OPERATOR = UUID(int=801)
OperationsClient = tuple[TestClient, dict[str, str], dict[str, str]]


def test_two_instances_expose_independent_redacted_counters_to_metrics_reader() -> None:
    reader = UUID(int=802)
    token, operator_token = uuid4().hex, uuid4().hex
    identity = DemoIdentity({reader: token, OPERATOR: operator_token})
    scrape = "/api/v1/admin/metrics/prometheus"
    headers = {"Authorization": f"Bearer {token}"}
    operator = {"Authorization": f"Bearer {operator_token}"}
    label = 'healthassist_failures_total{kind="http",name="/api/v1/knowledge/search"}'

    def build():
        return create_app(
            identity=identity, operations_admins={OPERATOR}, metrics_readers={reader}
        )

    with TestClient(build()) as a, TestClient(build()) as b:
        assert a.get(scrape).status_code == 401
        assert a.get(scrape, headers=operator).status_code == 403
        assert a.get(METRICS, headers=headers).status_code == 403
        for client in (a, b, b):
            assert (
                client.post(
                    "/api/v1/knowledge/search?ignored=synthetic-secret",
                    json={"query": "synthetic-private-query"},
                ).status_code
                == 503
            )
        for client, count in ((a, 1), (b, 2)):
            result = client.get(scrape, headers=headers).raise_for_status()
            assert result.headers["Cache-Control"] == "no-store"
            assert result.headers["Content-Type"].startswith(
                "text/plain; version=0.0.4"
            )
            assert f"{label} {count}" in result.text
            assert "synthetic-" not in result.text
            assert token not in result.text
            assert client.get(METRICS, headers=operator).json()["alerts"] == []
        assert (
            a.get(scrape, headers=headers).text == a.get(scrape, headers=headers).text
        )


@pytest.fixture
def operations(database_url: str) -> Iterator[OperationsClient]:
    reviewer, operator = uuid4().hex, uuid4().hex
    with TestClient(
        create_app(
            database_url=database_url,
            identity=DemoIdentity({REVIEWER: reviewer, OPERATOR: operator}),
            knowledge_reviewers={REVIEWER},
            operations_admins={OPERATOR},
            message_key=Fernet.generate_key(),
        )
    ) as client:
        yield (
            client,
            {"Authorization": f"Bearer {reviewer}"},
            {"Authorization": f"Bearer {operator}"},
        )


def test_knowledge_audit_is_paged_filtered_and_separate_from_reviewer_role(
    operations: OperationsClient,
) -> None:
    """FR-09 / T21, T23."""
    client, reviewer, operator = operations
    assert client.get(AUDIT).status_code == 401
    assert client.get(AUDIT, headers=reviewer).status_code == 403
    assert client.get(KNOWLEDGE, headers=operator).status_code == 403
    document = {
        "source_key": "operations-audit-fixture",
        "version": "v1",
        "title": "合成运营资料",
        "source": "合成来源",
        "audience": "general",
        "effective_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        "chunks": [{"section": "演示", "content": "synthetic-audit-sensitive-field"}],
    }
    document_id = (
        client.post(KNOWLEDGE, headers=reviewer, json=document)
        .raise_for_status()
        .json()["document_id"]
    )
    actions = f"{KNOWLEDGE}/{document_id}/actions"
    client.post(actions, headers=reviewer, json={"action": "review"}).raise_for_status()
    client.post(
        actions,
        headers=reviewer,
        json={
            "action": "publish",
            "expected_published_id": None,
        },
    ).raise_for_status()
    response = client.get(
        AUDIT, headers=operator, params={"limit": 2, "document_id": document_id}
    )
    assert response.headers["Cache-Control"] == "no-store"
    first = response.raise_for_status().json()
    assert [item["action"] for item in first["items"]] == ["publish", "review"]
    assert all(item["actor_id"] == str(REVIEWER) for item in first["items"])
    assert all(
        set(item)
        == {
            "event_id",
            "actor_id",
            "action",
            "document_id",
            "related_document_id",
            "created_at",
        }
        for item in first["items"]
    )
    assert "synthetic-audit-sensitive-field" not in response.text
    second = (
        client.get(
            AUDIT,
            headers=operator,
            params={
                "before_event_id": first["next_before_event_id"],
                "document_id": document_id,
            },
        )
        .raise_for_status()
        .json()
    )
    assert [item["action"] for item in second["items"]] == ["import"]
    assert second["next_before_event_id"] is None
    assert (
        client.get(
            AUDIT, headers=operator, params={"document_id": str(uuid4())}
        ).json()["items"]
        == []
    )


def test_operational_counts_alert_on_faults_and_exclude_private_values(
    operations: OperationsClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-09 / T23."""
    client, reviewer, operator = operations
    assert client.get(METRICS).status_code == 401
    assert client.get(METRICS, headers=reviewer).status_code == 403

    def failed(*args, **kwargs):
        raise SemanticUnavailable("synthetic-exception-content")

    monkeypatch.setattr(knowledge_api, "search_knowledge", failed)
    thread_id = (
        client.post("/api/v1/conversations", headers=reviewer)
        .raise_for_status()
        .json()["thread_id"]
    )
    client.post(
        f"/api/v1/conversations/{thread_id}/messages",
        headers=reviewer,
        json={"message": "synthetic-health-content"},
    ).raise_for_status()
    for _ in range(3):
        result = client.post(
            "/api/v1/knowledge/search?debug=synthetic-query-value",
            json={"query": "synthetic-query-body"},
        )
        assert result.status_code == 503
    for _ in range(3):
        assert client.get("/synthetic-private-path").status_code == 404
    response = client.get(METRICS, headers=operator)
    assert response.headers["Cache-Control"] == "no-store"
    metrics = response.raise_for_status().json()
    assert {
        "kind": "dialogue",
        "name": "none",
        "result": "degraded",
        "count": 1,
    } in metrics["counts"]
    assert {
        "kind": "http",
        "name": "/api/v1/knowledge/search",
        "result": "503",
        "count": 3,
    } in metrics["counts"]
    assert {
        "kind": "tool",
        "name": "knowledge.search",
        "result": "error",
        "count": 3,
    } in metrics["counts"]
    assert metrics["alerts"] == [
        {"kind": "http", "name": "/api/v1/knowledge/search", "failures": 3},
        {"kind": "tool", "name": "knowledge.search", "failures": 3},
    ]
    assert client.get(METRICS, headers=operator).json() == metrics
    for private in (
        "synthetic-health-content",
        "synthetic-query-value",
        "synthetic-query-body",
        "synthetic-exception-content",
        "synthetic-private-path",
        thread_id,
        reviewer["Authorization"],
        operator["Authorization"],
    ):
        assert private not in response.text
