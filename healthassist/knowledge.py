from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
)
from sqlalchemy import (
    Column,
    Connection,
    DateTime,
    Engine,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    RowMapping,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from healthassist.evidence_policy import allows_public_evidence


class Audience(StrEnum):
    GENERAL = "general"
    ADULT = "adult"
    CHILD = "child"
    PREGNANCY = "pregnancy"


class PublicationStatus(StrEnum):
    DRAFT = "draft"
    REVIEWED = "reviewed"
    PUBLISHED = "published"
    WITHDRAWN = "withdrawn"


class KnowledgeConflict(Exception):
    pass


class KnowledgeNotFound(Exception):
    pass


NEXT_STATUS = {
    PublicationStatus.DRAFT: PublicationStatus.REVIEWED,
    PublicationStatus.REVIEWED: PublicationStatus.PUBLISHED,
    PublicationStatus.PUBLISHED: PublicationStatus.WITHDRAWN,
}
PUBLICATION_TARGETS = {
    "review": PublicationStatus.REVIEWED,
    "publish": PublicationStatus.PUBLISHED,
    "withdraw": PublicationStatus.WITHDRAWN,
}
PUBLICATION_ACTIONS = {status: name for name, status in PUBLICATION_TARGETS.items()}
metadata = MetaData()
knowledge_documents = Table(
    "knowledge_documents",
    metadata,
    Column("document_id", Uuid, primary_key=True),
    Column("source_key", String(64), nullable=False),
    Column("version", String(64), nullable=False),
    Column("title", String(160), nullable=False),
    Column("source", String(160), nullable=False),
    Column("source_url", Text),
    Column("audience", String(16), nullable=False),
    Column("effective_at", DateTime(timezone=True), nullable=False),
    Column("status", String(16), nullable=False),
    Column("superseded_by", Uuid),
    Column(
        "changed_at", DateTime(timezone=True), server_default=func.now(), nullable=False
    ),
    UniqueConstraint("source_key", "version", name="uq_knowledge_source_version"),
)
published = knowledge_documents.c.status == PublicationStatus.PUBLISHED.value
Index(
    "uq_knowledge_published_source",
    knowledge_documents.c.source_key,
    unique=True,
    sqlite_where=published,
    postgresql_where=published,
)
knowledge_chunks = Table(
    "knowledge_chunks",
    metadata,
    Column("chunk_id", Uuid, primary_key=True),
    Column(
        "document_id",
        Uuid,
        ForeignKey("knowledge_documents.document_id"),
        nullable=False,
    ),
    Column("position", Integer, nullable=False),
    Column("section", String(160), nullable=False),
    Column("content", Text, nullable=False),
    UniqueConstraint("document_id", "position", name="uq_knowledge_chunk_position"),
)
knowledge_admin_events = Table(
    "knowledge_admin_events",
    metadata,
    Column("event_id", Integer, primary_key=True),
    Column("actor_id", Uuid),
    Column("action", String(16), nullable=False),
    Column(
        "document_id",
        Uuid,
        ForeignKey("knowledge_documents.document_id"),
        nullable=False,
    ),
    Column("related_document_id", Uuid, ForeignKey("knowledge_documents.document_id")),
    Column(
        "created_at", DateTime(timezone=True), server_default=func.now(), nullable=False
    ),
)
Index("ix_knowledge_admin_events_document_id", knowledge_admin_events.c.document_id)

IndexCheck = Callable[[Connection, UUID], None]


class ChunkDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ]
    content: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]


class KnowledgeDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_key: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")]
    version: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
    ]
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ]
    source: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ]
    source_url: HttpUrl | None = None
    audience: Audience
    effective_at: AwareDatetime
    chunks: Annotated[list[ChunkDraft], Field(min_length=1, max_length=100)]

    @field_validator("source_url")
    @classmethod
    def source_without_credentials(cls, url: HttpUrl | None) -> HttpUrl | None:
        if url is not None and (url.username is not None or url.password is not None):
            raise ValueError("来源地址不能包含凭据")
        return url


def knowledge_utc(timestamp: datetime) -> datetime:
    return (
        timestamp.astimezone(UTC) if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)
    )


def may_transition(current: PublicationStatus, target: PublicationStatus) -> bool:
    return NEXT_STATUS.get(current) == target


def may_roll_back(
    status: PublicationStatus,
    superseded_by: UUID | None,
    active_id: UUID,
    effective_at: datetime,
    now: datetime,
) -> bool:
    return (
        status is PublicationStatus.WITHDRAWN
        and superseded_by == active_id
        and knowledge_utc(effective_at) <= now
    )


def _record_event(
    connection: Connection,
    actor_id: UUID | None,
    action: str,
    document_id: UUID,
    related_document_id: UUID | None = None,
) -> None:
    connection.execute(
        insert(knowledge_admin_events).values(
            actor_id=actor_id,
            action=action,
            document_id=document_id,
            related_document_id=related_document_id,
        )
    )


def import_draft(
    engine: Engine, document: KnowledgeDraft, *, actor_id: UUID | None = None
) -> UUID:
    document_id = uuid4()
    entries = [
        {
            "chunk_id": uuid4(),
            "document_id": document_id,
            "position": position,
            "section": chunk.section,
            "content": chunk.content,
        }
        for position, chunk in enumerate(document.chunks, start=1)
    ]
    try:
        with engine.begin() as connection:
            connection.execute(
                insert(knowledge_documents).values(
                    document_id=document_id,
                    source_key=document.source_key,
                    version=document.version,
                    title=document.title,
                    source=document.source,
                    source_url=str(document.source_url)
                    if document.source_url
                    else None,
                    audience=document.audience.value,
                    effective_at=knowledge_utc(document.effective_at),
                    status=PublicationStatus.DRAFT.value,
                )
            )
            connection.execute(insert(knowledge_chunks), entries)
            _record_event(connection, actor_id, "import", document_id)
    except IntegrityError:
        raise KnowledgeConflict("知识来源版本已存在或片段冲突") from None
    return document_id


@dataclass(frozen=True)
class VersionState:
    status: PublicationStatus
    effective_at: datetime
    superseded_by: UUID | None


def _lock_versions(
    connection: Connection, document_id: UUID
) -> tuple[VersionState, UUID | None]:
    documents = knowledge_documents.c
    if connection.dialect.name == "sqlite":
        source_key = connection.execute(
            update(knowledge_documents)
            .where(documents.document_id == document_id)
            .values(status=documents.status)
            .returning(documents.source_key)
        ).scalar_one_or_none()
    else:
        source_key = connection.execute(
            select(documents.source_key).where(documents.document_id == document_id)
        ).scalar_one_or_none()
        if source_key is not None:
            # Lock the source rather than individual versions so competing drafts agree
            # on which version is active, including when there is no publication yet.
            connection.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(source_key, 0)))
            )
    if source_key is None:
        raise KnowledgeNotFound
    row = connection.execute(
        select(documents.status, documents.effective_at, documents.superseded_by).where(
            documents.document_id == document_id
        )
    ).one()
    current = VersionState(
        PublicationStatus(row.status), row.effective_at, row.superseded_by
    )
    active = connection.execute(
        select(documents.document_id).where(
            documents.source_key == source_key, published
        )
    ).scalar_one_or_none()
    return current, active


def _set_status(
    connection: Connection,
    document_id: UUID,
    status: PublicationStatus,
    now: datetime,
    *,
    superseded_by: UUID | None = None,
) -> None:
    connection.execute(
        update(knowledge_documents)
        .where(knowledge_documents.c.document_id == document_id)
        .values(status=status.value, changed_at=now, superseded_by=superseded_by)
    )


def checked_document_chunks(
    connection: Connection, document_id: UUID
) -> Sequence[RowMapping]:
    docs, chunks = knowledge_documents.c, knowledge_chunks.c
    excerpts = (
        connection.execute(
            select(
                chunks.chunk_id, docs.title, docs.source, chunks.section, chunks.content
            )
            .select_from(knowledge_documents.join(knowledge_chunks))
            .where(docs.document_id == document_id)
            .order_by(chunks.position)
        )
        .mappings()
        .all()
    )
    if any(
        not allows_public_evidence(
            row["title"], row["source"], row["section"], row["content"]
        )
        for row in excerpts
    ):
        raise KnowledgeConflict("知识版本含被公开证据规则拦截的内容，请查看预览并更正")
    return excerpts


def change_status(
    engine: Engine,
    document_id: UUID,
    target: PublicationStatus,
    now: datetime,
    *,
    actor_id: UUID | None = None,
    expected_published_id: UUID | None = None,
    check_index: IndexCheck | None = None,
) -> None:
    try:
        with engine.begin() as connection:
            current, active = _lock_versions(connection, document_id)
            if current.status is target:
                if (
                    target is PublicationStatus.WITHDRAWN
                    and current.superseded_by is not None
                ):
                    _set_status(connection, document_id, target, now)
                    _record_event(connection, actor_id, "withdraw", document_id)
                return
            if not may_transition(current.status, target):
                raise KnowledgeConflict("知识版本状态不允许此次变更")
            displaced = None
            if target is PublicationStatus.PUBLISHED:
                if actor_id is not None and active != expected_published_id:
                    raise KnowledgeConflict("在用知识版本已变更，请重新核对")
                if knowledge_utc(current.effective_at) > now:
                    raise KnowledgeConflict("知识版本尚未生效")
                checked_document_chunks(connection, document_id)
                if check_index is not None:
                    check_index(connection, document_id)
                if active is not None:
                    _set_status(
                        connection,
                        active,
                        PublicationStatus.WITHDRAWN,
                        now,
                        superseded_by=document_id,
                    )
                    displaced = active
            _set_status(connection, document_id, target, now)
            _record_event(
                connection,
                actor_id,
                PUBLICATION_ACTIONS[target],
                document_id,
                displaced,
            )
    except IntegrityError:
        raise KnowledgeConflict("来源发布状态已变更，请重新核对") from None


def rollback_publication(
    engine: Engine,
    document_id: UUID,
    expected_published_id: UUID,
    now: datetime,
    *,
    actor_id: UUID,
    check_index: IndexCheck | None = None,
) -> None:
    try:
        with engine.begin() as connection:
            previous, active = _lock_versions(connection, document_id)
            if active == document_id:
                events = knowledge_admin_events.c
                last = connection.execute(
                    select(events.action, events.related_document_id)
                    .where(events.document_id == document_id)
                    .order_by(events.event_id.desc())
                    .limit(1)
                ).one_or_none()
                if last == ("rollback", expected_published_id):
                    return
            if active != expected_published_id or not may_roll_back(
                previous.status,
                previous.superseded_by,
                expected_published_id,
                previous.effective_at,
                now,
            ):
                raise KnowledgeConflict("该版本无法从当前在用版本回滚")
            checked_document_chunks(connection, document_id)
            if check_index is not None:
                check_index(connection, document_id)
            _set_status(
                connection, expected_published_id, PublicationStatus.WITHDRAWN, now
            )
            _set_status(connection, document_id, PublicationStatus.PUBLISHED, now)
            _record_event(
                connection, actor_id, "rollback", document_id, expected_published_id
            )
    except IntegrityError:
        raise KnowledgeConflict("来源发布状态已变更，请重新核对") from None
