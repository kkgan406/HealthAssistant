import re
from collections.abc import Mapping
from datetime import datetime
from itertools import islice
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    RowMapping,
    case,
    literal,
    select,
)

from healthassist.evidence_policy import allows_public_evidence
from healthassist.knowledge import (
    Audience,
    knowledge_chunks,
    knowledge_documents,
    knowledge_utc,
    published,
)

MAX_TERMS = 64
CANDIDATE_LIMIT = 30
EVIDENCE_LIMIT = 5
QUERY_SEGMENTS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
CHUNKS_WITH_DOCUMENT = knowledge_chunks.join(knowledge_documents)


class Evidence(BaseModel):
    evidence_id: UUID
    document_id: UUID
    chunk_id: UUID
    title: str
    section: str
    source: str
    source_url: str | None = None
    version: str
    audience: Audience
    effective_at: datetime
    status: Literal["published"] = "published"
    content: str
    evidence_url: str


class EvidenceHit(Evidence):
    score: float


def search_terms(query: str) -> tuple[str, ...]:
    tokens: dict[str, None] = {}
    for segment in QUERY_SEGMENTS.findall(query.casefold()):
        if segment.isascii():
            tokens[segment] = None
        else:
            tokens.update(
                dict.fromkeys(
                    segment[index : index + 2] for index in range(len(segment) - 1)
                )
            )
    return tuple(islice(tokens, MAX_TERMS))


def visible_for(audience: Audience, now: datetime) -> tuple[ColumnElement[bool], ...]:
    documents = knowledge_documents.c
    return (
        published,
        documents.effective_at <= now,
        documents.audience.in_((Audience.GENERAL.value, audience.value)),
    )


def evidence_fields(row: RowMapping, audience: Audience) -> dict[str, object]:
    return {
        **row,
        "evidence_id": row["chunk_id"],
        "effective_at": knowledge_utc(row["effective_at"]),
        "evidence_url": f"/api/v1/evidence/{row['chunk_id']}?audience={audience.value}",
    }


def load_visible(
    engine: Engine, chunk_ids: list[UUID], audience: Audience, now: datetime
) -> dict[UUID, dict[str, object]]:
    with engine.connect() as connection:
        return load_visible_on_connection(connection, chunk_ids, audience, now)


def load_visible_on_connection(
    connection: Connection, chunk_ids: list[UUID], audience: Audience, now: datetime
) -> dict[UUID, dict[str, object]]:
    chunks = knowledge_chunks.c
    documents = knowledge_documents.c
    query = (
        select(
            chunks.chunk_id,
            chunks.document_id,
            chunks.section,
            chunks.content,
            documents.title,
            documents.source,
            documents.source_url,
            documents.version,
            documents.audience,
            documents.effective_at,
        )
        .select_from(CHUNKS_WITH_DOCUMENT)
        .where(*visible_for(audience, now), chunks.chunk_id.in_(chunk_ids))
    )
    rows = connection.execute(query).mappings().all()
    return {
        row["chunk_id"]: evidence_fields(row, audience)
        for row in rows
        if allows_public_evidence(
            row["title"], row["source"], row["section"], row["content"]
        )
    }


def rebuild_evidence(
    scores: Mapping[UUID, float], visible: Mapping[UUID, dict[str, object]]
) -> list[EvidenceHit]:
    return [
        EvidenceHit.model_validate({**visible[evidence_id], "score": score})
        for evidence_id, score in scores.items()
        if evidence_id in visible
    ][:EVIDENCE_LIMIT]


def get_evidence(
    engine: Engine, evidence_id: UUID, audience: Audience, now: datetime
) -> Evidence | None:
    fields = load_visible(engine, [evidence_id], audience, now).get(evidence_id)
    return Evidence.model_validate(fields) if fields is not None else None


def search_knowledge(
    engine: Engine, query: str, audience: Audience, now: datetime
) -> list[EvidenceHit]:
    terms = search_terms(query)
    if not terms:
        return []
    chunks = knowledge_chunks.c
    coverage: ColumnElement[int] = literal(0)
    for term in terms:
        coverage += case((chunks.content.icontains(term, autoescape=True), 1), else_=0)
    matches = (
        select(chunks.chunk_id, coverage.label("overlap"))
        .select_from(CHUNKS_WITH_DOCUMENT)
        .where(*visible_for(audience, now), coverage >= (len(terms) + 1) // 2)
        .order_by(coverage.desc(), chunks.chunk_id)
        .limit(CANDIDATE_LIMIT)
    )
    with engine.connect() as connection:
        candidates = connection.execute(matches).all()
    if not candidates:
        return []
    visible = load_visible(
        engine, [chunk_id for chunk_id, _ in candidates], audience, now
    )
    scores = {
        chunk_id: round(overlap / len(terms), 4) for chunk_id, overlap in candidates
    }
    return rebuild_evidence(scores, visible)
