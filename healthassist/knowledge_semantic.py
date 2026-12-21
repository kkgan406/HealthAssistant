from dataclasses import dataclass
from datetime import datetime
from heapq import nsmallest
from math import fsum, hypot, isfinite
from typing import Protocol
from uuid import UUID

from opentelemetry.trace import Tracer
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Column,
    Connection,
    Engine,
    ForeignKey,
    Index,
    String,
    Table,
    Uuid,
    and_,
    func,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from healthassist.knowledge import (
    Audience,
    KnowledgeConflict,
    KnowledgeNotFound,
    PublicationStatus,
    checked_document_chunks,
    knowledge_chunks,
    knowledge_documents,
    metadata,
)
from healthassist.knowledge_search import (
    CANDIDATE_LIMIT,
    CHUNKS_WITH_DOCUMENT,
    EvidenceHit,
    load_visible,
    rebuild_evidence,
    visible_for,
)
from healthassist.model_control import ModelControl
from healthassist.telemetry import EMBEDDING_OPERATION, RERANK_OPERATION, trace_step

EMBEDDING_DIMENSIONS = 384
EMBEDDING_BATCH_SIZE = 16
INDEXABLE_STATUSES = (
    PublicationStatus.REVIEWED.value,
    PublicationStatus.PUBLISHED.value,
)
knowledge_embeddings = Table(
    "knowledge_embeddings",
    metadata,
    Column(
        "chunk_id",
        Uuid,
        ForeignKey("knowledge_chunks.chunk_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("model_id", String(120), primary_key=True),
    Column(
        "embedding",
        Vector(EMBEDDING_DIMENSIONS).with_variant(JSON(), "sqlite"),
        nullable=False,
    ),
)
Index("ix_knowledge_embeddings_model_id", knowledge_embeddings.c.model_id)


class SemanticUnavailable(Exception):
    pass


class Embedder(Protocol):
    @property
    def model_id(self) -> str: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    def score(self, query: str, passages: list[str]) -> list[float]: ...


def normalize_embedding(vector: list[float]) -> list[float]:
    if len(vector) != EMBEDDING_DIMENSIONS or any(
        type(number) not in (int, float) for number in vector
    ):
        raise SemanticUnavailable("Invalid embedding values")
    try:
        norm = hypot(*vector)
    except OverflowError:
        raise SemanticUnavailable("Invalid embedding values") from None
    if not norm or not isfinite(norm):
        raise SemanticUnavailable("Invalid embedding norm")
    return [coordinate / norm for coordinate in vector]


def validated_batch(embedder: Embedder, texts: list[str]) -> list[list[float]]:
    vectors = embedder.embed(texts)
    if len(vectors) != len(texts):
        raise SemanticUnavailable("Wrong embedding count")
    return [normalize_embedding(vector) for vector in vectors]


def require_indexable(
    connection: Connection, document_id: UUID, *, lock: bool = False
) -> None:
    documents = knowledge_documents.c
    owner = documents.document_id == document_id
    if lock and connection.dialect.name == "sqlite":
        row = connection.execute(
            update(knowledge_documents)
            .where(owner)
            .values(status=documents.status)
            .returning(documents.status, documents.superseded_by)
        ).one_or_none()
    else:
        query = select(documents.status, documents.superseded_by).where(owner)
        row = connection.execute(
            query.with_for_update() if lock else query
        ).one_or_none()
    if row is None:
        raise KnowledgeNotFound
    if row.status not in INDEXABLE_STATUSES and row.superseded_by is None:
        raise KnowledgeConflict("仅已审核、已发布或可回滚的版本可建立向量索引")


@dataclass(frozen=True)
class IndexCoverage:
    total_chunks: int
    indexed_chunks: int
    model_id: str | None

    @property
    def ready(self) -> bool:
        return self.total_chunks > 0 and (
            self.model_id is None or self.total_chunks == self.indexed_chunks
        )


def index_coverage(
    connection: Connection, document_id: UUID, model_id: str | None
) -> IndexCoverage:
    chunks = knowledge_chunks.c
    if model_id is None:
        total = connection.execute(
            select(func.count(chunks.chunk_id)).where(chunks.document_id == document_id)
        ).scalar_one()
        return IndexCoverage(total, 0, None)
    embeddings = knowledge_embeddings.c
    joined = knowledge_chunks.outerjoin(
        knowledge_embeddings,
        and_(chunks.chunk_id == embeddings.chunk_id, embeddings.model_id == model_id),
    )
    total, indexed = connection.execute(
        select(func.count(chunks.chunk_id), func.count(embeddings.chunk_id))
        .select_from(joined)
        .where(chunks.document_id == document_id)
    ).one()
    return IndexCoverage(total, indexed, model_id)


def require_ready_index(
    connection: Connection, document_id: UUID, model_id: str
) -> None:
    if not index_coverage(connection, document_id, model_id).ready:
        raise KnowledgeConflict("当前语义模型的知识索引尚未就绪")


def index_document(
    engine: Engine,
    document_id: UUID,
    embedder: Embedder,
    *,
    model_control: ModelControl | None = None,
) -> int:
    with engine.connect() as connection:
        require_indexable(connection, document_id)
        passages = checked_document_chunks(connection, document_id)
    entries = []
    check_revision = model_control.admit() if model_control is not None else None
    for start in range(0, len(passages), EMBEDDING_BATCH_SIZE):
        batch = passages[start : start + EMBEDDING_BATCH_SIZE]
        if check_revision is not None:
            check_revision()
        vectors = validated_batch(embedder, [row["content"] for row in batch])
        if check_revision is not None:
            check_revision()
        entries.extend(
            {
                "chunk_id": row["chunk_id"],
                "model_id": embedder.model_id,
                "embedding": vector,
            }
            for row, vector in zip(batch, vectors, strict=True)
        )
    if not entries:
        return 0
    create_insert = (
        sqlite_insert if engine.dialect.name == "sqlite" else postgres_insert
    )
    statement = create_insert(knowledge_embeddings)
    upsert = statement.on_conflict_do_update(
        index_elements=[
            knowledge_embeddings.c.chunk_id,
            knowledge_embeddings.c.model_id,
        ],
        set_={"embedding": statement.excluded.embedding},
    )
    with engine.begin() as connection:
        require_indexable(connection, document_id, lock=True)
        checked_document_chunks(connection, document_id)
        connection.execute(upsert, entries)
    return len(entries)


def vector_candidate_ids(
    engine: Engine,
    model_id: str,
    query_vector: list[float],
    audience: Audience,
    now: datetime,
) -> list[UUID]:
    embeddings = knowledge_embeddings.c
    joined = CHUNKS_WITH_DOCUMENT.join(knowledge_embeddings)
    filters = (*visible_for(audience, now), embeddings.model_id == model_id)
    with engine.connect() as connection:
        if engine.dialect.name == "postgresql":
            query = (
                select(embeddings.chunk_id)
                .select_from(joined)
                .where(*filters)
                .order_by(
                    embeddings.embedding.cosine_distance(query_vector),
                    embeddings.chunk_id,
                )
                .limit(CANDIDATE_LIMIT)
            )
            return list(connection.execute(query).scalars())
        rows = connection.execute(
            select(embeddings.chunk_id, embeddings.embedding)
            .select_from(joined)
            .where(*filters)
        )
        ranked = nsmallest(
            CANDIDATE_LIMIT,
            (
                (
                    -fsum(
                        left * right
                        for left, right in zip(vector, query_vector, strict=True)
                    ),
                    chunk_id,
                )
                for chunk_id, vector in rows
            ),
        )
    return [chunk_id for _, chunk_id in ranked]


@dataclass(frozen=True)
class SemanticRetriever:
    embedder: Embedder
    reranker: Reranker
    minimum_score: float = 0.5

    def __post_init__(self) -> None:
        if not 0 <= self.minimum_score <= 1:
            raise ValueError("精排阈值必须在 0 到 1 之间")

    def search(
        self,
        engine: Engine,
        query: str,
        audience: Audience,
        now: datetime,
        tracer: Tracer,
        *,
        model_control: ModelControl | None = None,
    ) -> list[EvidenceHit]:
        check_revision = model_control.admit() if model_control is not None else None
        with trace_step(tracer, EMBEDDING_OPERATION):
            vector = validated_batch(self.embedder, [query])[0]
        if check_revision is not None:
            check_revision()
        candidates = vector_candidate_ids(
            engine, self.embedder.model_id, vector, audience, now
        )
        if not candidates:
            return []
        visible = load_visible(engine, candidates, audience, now)
        candidate_ids = [chunk_id for chunk_id in candidates if chunk_id in visible]
        if not candidate_ids:
            return []
        passages = [str(visible[chunk_id]["content"]) for chunk_id in candidate_ids]
        if check_revision is not None:
            check_revision()
        with trace_step(tracer, RERANK_OPERATION):
            scores = self.reranker.score(query, passages)
            if len(scores) != len(candidate_ids) or any(
                type(score) not in (int, float) or not 0 <= score <= 1
                for score in scores
            ):
                raise SemanticUnavailable("Invalid rerank scores")
        if check_revision is not None:
            check_revision()
        eligible = [
            (chunk_id, score)
            for chunk_id, score in zip(candidate_ids, scores, strict=True)
            if score >= self.minimum_score
        ]
        if not eligible:
            return []
        confirmed = load_visible(
            engine, [chunk_id for chunk_id, _ in eligible], audience, now
        )
        ranked = sorted(eligible, key=lambda hit: -hit[1])
        return rebuild_evidence(
            {chunk_id: round(score, 4) for chunk_id, score in ranked}, confirmed
        )
