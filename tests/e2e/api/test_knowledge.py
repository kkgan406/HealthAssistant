from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from healthassist import knowledge_search
from healthassist.knowledge import (
    Audience,
    ChunkDraft,
    KnowledgeConflict,
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.main import create_app

SEARCH = "/api/v1/knowledge/search"
QUERY = {"query": "合成资料订单说明", "audience": "general"}


def draft(
    now: datetime, version: str = "v1", *, audience: Audience = Audience.GENERAL
) -> KnowledgeDraft:
    return KnowledgeDraft(
        source_key="synthetic-orders",
        version=version,
        title="合成资料",
        source="内部合成演示",
        audience=audience,
        effective_at=now - timedelta(hours=1),
        chunks=[
            ChunkDraft(
                section="演示第 1 节",
                content=f"合成资料订单说明 {version}。演示订单仅表示购买行为。",
            )
        ],
    )


def test_visibility_follows_review_publication_replacement_and_withdrawal(
    client: TestClient, database_url: str
) -> None:
    """FR-04 / T01, T11 and T21."""
    now = datetime.now(UTC)
    engine = create_engine(database_url)
    try:
        first = import_draft(engine, draft(now))
        with pytest.raises(KnowledgeConflict):
            change_status(engine, first, PublicationStatus.PUBLISHED, now)
        assert (
            client.post(SEARCH, json=QUERY).json()["status"] == "insufficient_evidence"
        )
        change_status(engine, first, PublicationStatus.REVIEWED, now)
        assert client.post(SEARCH, json=QUERY).json()["evidence"] == []
        change_status(engine, first, PublicationStatus.PUBLISHED, now)
        response = client.post(SEARCH, json=QUERY)
        assert response.status_code == 200
        hit = response.json()["evidence"][0]
        assert hit["document_id"] == str(first)
        assert hit["version"] == "v1"
        assert hit["content"] == draft(now).chunks[0].content
        assert hit["source"] == "内部合成演示"
        assert hit["section"] == "演示第 1 节"
        assert (
            client.get(hit["evidence_url"]).json()["evidence_id"] == hit["evidence_id"]
        )

        second = import_draft(engine, draft(now, "v2"))
        change_status(engine, second, PublicationStatus.REVIEWED, now)
        change_status(engine, second, PublicationStatus.PUBLISHED, now)
        evidence = client.post(SEARCH, json=QUERY).json()["evidence"]
        assert [item["version"] for item in evidence] == ["v2"]
        assert client.get(hit["evidence_url"]).status_code == 404
        change_status(engine, second, PublicationStatus.WITHDRAWN, now)
        assert client.get(evidence[0]["evidence_url"]).status_code == 404
        assert client.post(SEARCH, json=QUERY).json()["evidence"] == []
    finally:
        engine.dispose()


def test_future_versions_and_wrong_audiences_cannot_be_used(
    client: TestClient, database_url: str
) -> None:
    """FR-04 / T22, T25."""
    now = datetime.now(UTC)
    engine = create_engine(database_url)
    try:
        adult = import_draft(engine, draft(now, audience=Audience.ADULT))
        future = draft(now, "v2")
        future.effective_at = now + timedelta(days=1)
        later = import_draft(engine, future)
        for document in (adult, later):
            change_status(engine, document, PublicationStatus.REVIEWED, now)
        change_status(engine, adult, PublicationStatus.PUBLISHED, now)
        with pytest.raises(KnowledgeConflict):
            change_status(engine, later, PublicationStatus.PUBLISHED, now)

        for audience in ("general", "child", "pregnancy"):
            assert (
                client.post(SEARCH, json={**QUERY, "audience": audience}).json()[
                    "evidence"
                ]
                == []
            )
        hit = client.post(SEARCH, json={**QUERY, "audience": "adult"}).json()[
            "evidence"
        ][0]
        assert hit["version"] == "v1"
        assert client.get(hit["evidence_url"]).status_code == 200
        assert (
            client.get(
                f"/api/v1/evidence/{hit['evidence_id']}?audience=child"
            ).status_code
            == 404
        )
        assert client.get(f"/api/v1/evidence/{uuid4()}").status_code == 404
        assert (
            client.post(
                SEARCH, json={"query": "银河气象测绘", "audience": "adult"}
            ).json()["status"]
            == "insufficient_evidence"
        )
    finally:
        engine.dispose()


def test_public_urgent_navigation_precedes_knowledge_dependency() -> None:
    with TestClient(create_app()) as client:
        urgent = client.post(SEARCH, json={"query": "胸痛、呼吸困难"})
        assert urgent.status_code == 200
        assert urgent.json()["status"] == "urgent_navigation"
        assert urgent.json()["evidence"] == []
        unavailable = client.post(SEARCH, json=QUERY)
        assert unavailable.status_code == 503
        assert unavailable.json()["status"] == "unavailable"


def test_retrieval_discards_candidate_withdrawn_before_return(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine(database_url)
    now = datetime.now(UTC)
    try:
        document = import_draft(engine, draft(now))
        change_status(engine, document, PublicationStatus.REVIEWED, now)
        change_status(engine, document, PublicationStatus.PUBLISHED, now)
        original = knowledge_search.load_visible

        def withdraw_then_read(*args, **kwargs):
            change_status(
                engine, document, PublicationStatus.WITHDRAWN, datetime.now(UTC)
            )
            return original(*args, **kwargs)

        monkeypatch.setattr(knowledge_search, "load_visible", withdraw_then_read)
        response = client.post(SEARCH, json=QUERY)
        assert response.status_code == 200
        assert response.json()["status"] == "insufficient_evidence"
        assert response.json()["evidence"] == []
    finally:
        engine.dispose()
