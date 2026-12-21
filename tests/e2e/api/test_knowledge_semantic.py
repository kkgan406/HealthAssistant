from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine

from healthassist.knowledge import (
    Audience,
    ChunkDraft,
    KnowledgeConflict,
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

PATH = "/api/v1/knowledge/search"
QUERY = {"query": "请解释网页档案", "audience": "child"}
FIRST = "合成纸本记录"
PREFERRED = "合成电子目录"
ADULT = "成人专用合成片段"


class MockEmbedder:
    model_id = "synthetic-embedding"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [
            [
                1.0,
                0.3 if text == PREFERRED else 0.0,
                *([0.0] * (EMBEDDING_DIMENSIONS - 2)),
            ]
            for text in texts
        ]


class MockReranker:
    def __init__(self) -> None:
        self.seen: list[str] = []

    def score(self, query: str, passages: list[str]) -> list[float]:
        self.seen.extend(passages)
        return [0.95 if passage == PREFERRED else 0.6 for passage in passages]


def add_document(
    engine: Engine, content: str, key: str, audience: Audience = Audience.GENERAL
) -> UUID:
    now = datetime.now(UTC)
    return import_draft(
        engine,
        KnowledgeDraft(
            source_key=key,
            version="v1",
            title=content,
            source="内部合成资料",
            audience=audience,
            effective_at=now - timedelta(days=1),
            chunks=[ChunkDraft(section="演示", content=content)],
        ),
    )


def publish_and_index(
    engine: Engine, document_id: UUID, embedder: MockEmbedder
) -> None:
    now = datetime.now(UTC)
    change_status(engine, document_id, PublicationStatus.REVIEWED, now)
    assert index_document(engine, document_id, embedder) == 1
    change_status(engine, document_id, PublicationStatus.PUBLISHED, now)


def test_vector_recall_and_rerank_only_send_visible_candidates(
    database_url: str,
) -> None:
    """FR-04 / T01, T21 and T25."""
    engine = create_engine(database_url)
    embedder, reranker = MockEmbedder(), MockReranker()
    try:
        first = add_document(engine, FIRST, "synthetic-paper")
        preferred = add_document(engine, PREFERRED, "synthetic-catalog")
        adult = add_document(engine, ADULT, "synthetic-adult", Audience.ADULT)
        for document in (first, preferred, adult):
            publish_and_index(engine, document, embedder)
        assert index_document(engine, preferred, embedder) == 1
        draft = add_document(engine, "合成草稿", "synthetic-draft")
        with pytest.raises(KnowledgeConflict):
            index_document(engine, draft, embedder)

        app = create_app(
            database_url=database_url,
            knowledge_semantic=SemanticRetriever(embedder, reranker),
        )
        with TestClient(app) as client:
            payload = client.post(PATH, json=QUERY).json()
            assert payload["status"] == "success"
            assert payload["retrieval_mode"] == "semantic"
            assert [hit["content"] for hit in payload["evidence"]] == [PREFERRED, FIRST]
            assert reranker.seen == [FIRST, PREFERRED]
            change_status(
                engine, preferred, PublicationStatus.WITHDRAWN, datetime.now(UTC)
            )
            assert client.get(payload["evidence"][0]["evidence_url"]).status_code == 404
            reranker.seen.clear()
            assert [
                hit["content"]
                for hit in client.post(PATH, json=QUERY).json()["evidence"]
            ] == [FIRST]
            assert reranker.seen == [FIRST]
    finally:
        engine.dispose()


def test_bad_reranker_output_is_unavailable(database_url: str) -> None:
    class ContractBreakingReranker:
        def score(self, query: str, passages: list[str]) -> list[float]:
            return [1.5]

    engine = create_engine(database_url)
    embedder = MockEmbedder()
    try:
        publish_and_index(
            engine, add_document(engine, FIRST, "synthetic-paper"), embedder
        )
    finally:
        engine.dispose()
    retriever = SemanticRetriever(embedder, ContractBreakingReranker())
    with TestClient(
        create_app(database_url=database_url, knowledge_semantic=retriever)
    ) as client:
        response = client.post(PATH, json=QUERY)
    assert response.status_code == 503
    assert response.json()["evidence"] == []


def test_withdrawal_during_rerank_discards_candidate(database_url: str) -> None:
    engine = create_engine(database_url)
    embedder = MockEmbedder()
    try:
        document = add_document(engine, FIRST, "synthetic-paper")
        publish_and_index(engine, document, embedder)

        class WithdrawingReranker:
            def score(self, query: str, passages: list[str]) -> list[float]:
                assert passages == [FIRST]
                change_status(
                    engine, document, PublicationStatus.WITHDRAWN, datetime.now(UTC)
                )
                return [0.99]

        retriever = SemanticRetriever(embedder, WithdrawingReranker())
        with TestClient(
            create_app(database_url=database_url, knowledge_semantic=retriever)
        ) as client:
            result = client.post(PATH, json=QUERY)
        assert result.status_code == 200
        assert result.json()["status"] == "insufficient_evidence"
        assert result.json()["evidence"] == []
    finally:
        engine.dispose()
