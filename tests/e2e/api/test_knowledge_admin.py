from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import OperationalError

from healthassist import knowledge
from healthassist.identity import DemoIdentity
from healthassist.knowledge_semantic import (
    EMBEDDING_DIMENSIONS,
    SemanticRetriever,
    index_document,
)
from healthassist.main import create_app

ADMIN = "/api/v1/admin/knowledge"
SEARCH = "/api/v1/knowledge/search"
ACTOR = UUID(int=700)
AdminClients = tuple[TestClient, dict[str, str], dict[str, str]]


@pytest.fixture
def reviewer(database_url: str) -> Iterator[AdminClients]:
    token, regular_token = uuid4().hex, uuid4().hex
    identity = DemoIdentity({ACTOR: token, UUID(int=701): regular_token})
    with TestClient(
        create_app(
            database_url=database_url, identity=identity, knowledge_reviewers={ACTOR}
        )
    ) as client:
        yield (
            client,
            {"Authorization": f"Bearer {token}"},
            {"Authorization": f"Bearer {regular_token}"},
        )


def manifest(version: str) -> dict[str, object]:
    return {
        "source_key": "operations-fixture",
        "version": version,
        "title": "合成知识",
        "source": "合成演示",
        "audience": "general",
        "effective_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        "chunks": [{"section": "演示", "content": f"合成运营索引片段 {version}"}],
    }


def upload(client: TestClient, auth: dict[str, str], version: str) -> str:
    uploaded = client.post(ADMIN, headers=auth, json=manifest(version))
    assert uploaded.status_code == 201
    return str(uploaded.json()["document_id"])


def transition(
    client: TestClient,
    auth: dict[str, str],
    document_id: str,
    action: str,
    **options: str | None,
) -> Response:
    return client.post(
        f"{ADMIN}/{document_id}/actions",
        headers=auth,
        json={"action": action, **options},
    )


def evidence(client: TestClient) -> list[dict[str, str]]:
    return client.post(SEARCH, json={"query": "合成运营索引片段"}).json()["evidence"]


def test_reviewer_upload_preview_and_publication_write_redacted_audit(
    reviewer: AdminClients, database_url: str
) -> None:
    """FR-04, FR-09 / T21, T23."""
    client, auth, regular = reviewer
    assert client.get(ADMIN).status_code == 401
    assert client.get(ADMIN, headers=regular).status_code == 403
    assert client.get(f"{ADMIN}/{uuid4()}", headers=regular).status_code == 403
    assert client.post(ADMIN, headers=regular, json=manifest("v1")).status_code == 403
    first = upload(client, auth, "v1")
    listing = client.get(ADMIN, headers=auth).raise_for_status()
    assert listing.json()["items"][0]["status"] == "draft"
    assert listing.headers["Cache-Control"] == "no-store"
    preview = client.get(f"{ADMIN}/{first}", headers=auth).raise_for_status().json()
    assert preview["chunks"][0]["content"] == "合成运营索引片段 v1"
    assert preview["index"]["ready"] is True
    assert client.get(f"{ADMIN}/{first}", headers=regular).status_code == 403
    assert transition(client, regular, first, "review").status_code == 403
    assert evidence(client) == []
    assert (
        transition(
            client, auth, first, "publish", expected_published_id=None
        ).status_code
        == 409
    )
    assert transition(client, auth, first, "review").status_code == 200
    assert evidence(client) == []
    assert transition(client, auth, first, "publish").status_code == 422
    assert (
        transition(
            client, auth, first, "publish", expected_published_id=None
        ).status_code
        == 200
    )
    assert (
        transition(
            client, auth, first, "publish", expected_published_id=None
        ).status_code
        == 200
    )
    assert [hit["version"] for hit in evidence(client)] == ["v1"]
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            events = connection.execute(
                text(
                    "SELECT actor_id, action FROM knowledge_admin_events ORDER BY event_id"
                )
            ).all()
    finally:
        engine.dispose()
    assert events == [
        (ACTOR.hex, "import"),
        (ACTOR.hex, "review"),
        (ACTOR.hex, "publish"),
    ]


def test_rollback_restores_predecessor_and_respects_explicit_withdrawal(
    reviewer: AdminClients,
) -> None:
    """FR-04, FR-09 / T21."""
    client, auth, _ = reviewer
    first = upload(client, auth, "v1")
    second = upload(client, auth, "v2")
    third = upload(client, auth, "v3")
    for version in (first, second, third):
        transition(client, auth, version, "review").raise_for_status()
    transition(
        client, auth, first, "publish", expected_published_id=None
    ).raise_for_status()
    first_url = evidence(client)[0]["evidence_url"]
    transition(
        client, auth, second, "publish", expected_published_id=first
    ).raise_for_status()
    second_url = evidence(client)[0]["evidence_url"]
    assert client.get(first_url).status_code == 404
    assert (
        transition(
            client, auth, first, "rollback", expected_published_id=third
        ).status_code
        == 409
    )
    transition(
        client, auth, first, "rollback", expected_published_id=second
    ).raise_for_status()
    transition(
        client, auth, first, "rollback", expected_published_id=second
    ).raise_for_status()
    assert client.get(first_url).status_code == 200
    assert client.get(second_url).status_code == 404
    assert [hit["version"] for hit in evidence(client)] == ["v1"]
    transition(
        client, auth, third, "publish", expected_published_id=first
    ).raise_for_status()
    transition(client, auth, first, "withdraw").raise_for_status()
    assert (
        transition(
            client, auth, first, "rollback", expected_published_id=third
        ).status_code
        == 409
    )
    assert [hit["version"] for hit in evidence(client)] == ["v3"]


def test_concurrent_competing_publications_require_same_active_version(
    reviewer: AdminClients,
) -> None:
    """FR-09 / T20, T21."""
    client, auth, _ = reviewer
    candidates = [upload(client, auth, version) for version in ("v1", "v2")]
    for candidate in candidates:
        transition(client, auth, candidate, "review").raise_for_status()
    barrier = Barrier(2, timeout=4)

    def publish(document_id: str) -> int:
        barrier.wait()
        return transition(
            client, auth, document_id, "publish", expected_published_id=None
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(publish, candidates)) == [200, 409]
    assert len(evidence(client)) == 1


def test_semantic_publication_requires_complete_index_for_the_active_model(
    database_url: str,
) -> None:
    """FR-09 / T21."""
    token = uuid4().hex
    auth = {"Authorization": f"Bearer {token}"}
    identity = DemoIdentity({ACTOR: token})
    embedder = Mock()
    embedder.model_id = "synthetic-model"
    embedder.embed.side_effect = lambda texts: [
        [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1) for _ in texts
    ]
    with TestClient(
        create_app(
            database_url=database_url,
            identity=identity,
            knowledge_reviewers={ACTOR},
            knowledge_semantic=SemanticRetriever(embedder, Mock()),
        )
    ) as client:
        target = upload(client, auth, "v1")
        transition(client, auth, target, "review").raise_for_status()
        preview = f"{ADMIN}/{target}"
        assert client.get(preview, headers=auth).json()["index"] == {
            "ready": False,
            "model_id": "synthetic-model",
            "total_chunks": 1,
            "indexed_chunks": 0,
        }
        assert (
            transition(
                client, auth, target, "publish", expected_published_id=None
            ).status_code
            == 409
        )
        engine = create_engine(database_url)
        try:
            assert index_document(engine, UUID(target), embedder) == 1
        finally:
            engine.dispose()
        assert client.get(preview, headers=auth).json()["index"]["ready"] is True
        assert (
            transition(
                client, auth, target, "publish", expected_published_id=None
            ).status_code
            == 200
        )


def test_failed_audit_write_rolls_back_replacement_and_allows_retry(
    reviewer: AdminClients, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-09 / T21, T23."""
    client, auth, _ = reviewer
    first = upload(client, auth, "v1")
    second = upload(client, auth, "v2")
    for document in (first, second):
        transition(client, auth, document, "review").raise_for_status()
    transition(
        client, auth, first, "publish", expected_published_id=None
    ).raise_for_status()
    record_event = knowledge._record_event

    def interrupted(
        connection: Connection,
        actor_id: UUID | None,
        action: str,
        document_id: UUID,
        related_document_id: UUID | None = None,
    ) -> None:
        record_event(connection, actor_id, action, document_id, related_document_id)
        raise OperationalError(None, None, RuntimeError("synthetic audit failure"))

    with monkeypatch.context() as patch:
        patch.setattr(knowledge, "_record_event", interrupted)
        assert (
            transition(
                client, auth, second, "publish", expected_published_id=first
            ).status_code
            == 503
        )
        assert [hit["version"] for hit in evidence(client)] == ["v1"]
        assert (
            client.get(f"{ADMIN}/{second}", headers=auth).json()["status"] == "reviewed"
        )
    transition(
        client, auth, second, "publish", expected_published_id=first
    ).raise_for_status()
    assert [hit["version"] for hit in evidence(client)] == ["v2"]
