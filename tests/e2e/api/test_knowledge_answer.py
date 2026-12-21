import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from healthassist.knowledge import (
    Audience,
    ChunkDraft,
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.knowledge_answer import AnswerCandidate
from healthassist.knowledge_semantic import SemanticUnavailable
from healthassist.main import create_app

PATH = "/api/v1/knowledge/answer"
QUERY = {"query": "合成资料订单说明", "audience": "general"}
SOURCE_TEXT = "合成资料订单说明。本片段仅用于内部演示，记录表示购买行为。"


class SelectingModel:
    def __init__(self) -> None:
        self.calls = 0

    def select(self, question: str, candidates: Sequence[AnswerCandidate]) -> str:
        self.calls += 1
        return json.dumps(
            {"outcome": "answer", "evidence_ids": [str(candidates[0].evidence_id)]}
        )


@pytest.fixture
def published_document(database_url: str) -> UUID:
    now = datetime.now(UTC)
    engine = create_engine(database_url)
    try:
        document_id = import_draft(
            engine,
            KnowledgeDraft(
                source_key="answer-demo",
                version="v1",
                title="合成资料",
                source="内部合成演示",
                audience=Audience.GENERAL,
                effective_at=now - timedelta(days=1),
                chunks=[ChunkDraft(section="演示", content=SOURCE_TEXT)],
            ),
        )
        change_status(engine, document_id, PublicationStatus.REVIEWED, now)
        change_status(engine, document_id, PublicationStatus.PUBLISHED, now)
        return document_id
    finally:
        engine.dispose()


def test_answer_uses_exact_cited_text_and_preserves_its_conditions(
    database_url: str, published_document: UUID
) -> None:
    """FR-04, FR-07 / T01 and T22."""
    selector = SelectingModel()
    with TestClient(
        create_app(database_url=database_url, evidence_selector=selector)
    ) as client:
        response = client.post(PATH, json=QUERY)
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "success"
        assert payload["answer_mode"] == "model_selected"
        assert payload["statements"] == [
            {"evidence_id": payload["evidence"][0]["evidence_id"], "text": SOURCE_TEXT}
        ]
        assert (
            client.get(payload["evidence"][0]["evidence_url"]).json()["content"]
            == SOURCE_TEXT
        )
        insufficient = client.post(PATH, json={"query": "银河气象测绘"})
        assert insufficient.json()["status"] == "insufficient_evidence"
        assert insufficient.json()["statements"] == []
        urgent = client.post(PATH, json={"query": "胸痛、呼吸困难"})
        assert urgent.json()["status"] == "urgent_navigation"
    assert selector.calls == 1


def test_forged_citation_and_untrusted_text_fall_back_to_verified_original(
    database_url: str, published_document: UUID
) -> None:
    """FR-07 / T15 and T22."""
    forged_id = str(uuid4())

    class ForgingModel:
        def select(self, question: str, candidates: Sequence[AnswerCandidate]) -> str:
            return json.dumps(
                {
                    "outcome": "answer",
                    "evidence_ids": [forged_id],
                    "answer": "synthetic untrusted text",
                }
            )

    with TestClient(
        create_app(database_url=database_url, evidence_selector=ForgingModel())
    ) as client:
        response = client.post(PATH, json=QUERY)
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["answer_mode"] == "extractive"
    assert payload["statements"][0]["text"] == SOURCE_TEXT
    assert forged_id not in response.text
    assert "synthetic untrusted text" not in response.text


def test_citation_withdrawn_during_selection_never_reaches_answer(
    database_url: str, published_document: UUID
) -> None:
    engine = create_engine(database_url)

    class WithdrawingModel(SelectingModel):
        def select(self, question: str, candidates: Sequence[AnswerCandidate]) -> str:
            change_status(
                engine,
                published_document,
                PublicationStatus.WITHDRAWN,
                datetime.now(UTC),
            )
            return super().select(question, candidates)

    try:
        with TestClient(
            create_app(database_url=database_url, evidence_selector=WithdrawingModel())
        ) as client:
            payload = client.post(PATH, json=QUERY).json()
        assert payload["status"] == "insufficient_evidence"
        assert payload["statements"] == payload["evidence"] == []
    finally:
        engine.dispose()


def test_selector_abstention_differs_from_network_failure(
    database_url: str, published_document: UUID
) -> None:
    class AbstainingModel:
        def select(self, question: str, candidates: Sequence[AnswerCandidate]) -> str:
            return '{"outcome":"insufficient_evidence","evidence_ids":[]}'

    class UnavailableModel:
        def select(self, question: str, candidates: Sequence[AnswerCandidate]) -> str:
            raise SemanticUnavailable("synthetic-private-service-error")

    with TestClient(
        create_app(database_url=database_url, evidence_selector=AbstainingModel())
    ) as client:
        response = client.post(PATH, json=QUERY)
        assert response.json()["status"] == "insufficient_evidence"
        assert response.json()["statements"] == []
    with TestClient(
        create_app(database_url=database_url, evidence_selector=UnavailableModel())
    ) as client:
        response = client.post(PATH, json=QUERY)
        assert response.json()["status"] == "degraded"
        assert response.json()["statements"][0]["text"] == SOURCE_TEXT
        assert "synthetic-private-service-error" not in response.text
