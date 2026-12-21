from collections.abc import Callable, Collection
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError

from healthassist.evidence_policy import allows_public_evidence
from healthassist.http_auth import NO_STORE, authenticated_user
from healthassist.identity import IdentityProvider
from healthassist.knowledge import (
    PUBLICATION_TARGETS,
    Audience,
    KnowledgeConflict,
    KnowledgeDraft,
    KnowledgeNotFound,
    PublicationStatus,
    change_status,
    import_draft,
    knowledge_chunks,
    knowledge_documents,
    knowledge_utc,
    rollback_publication,
)
from healthassist.knowledge_semantic import index_coverage, require_ready_index


class KnowledgeVersion(BaseModel):
    document_id: UUID
    source_key: str
    version: str
    title: str
    source: str
    source_url: str | None
    audience: Audience
    effective_at: datetime
    status: PublicationStatus
    changed_at: datetime
    superseded_by: UUID | None

    @field_validator("effective_at", "changed_at")
    @classmethod
    def timestamps_in_utc(cls, value: datetime) -> datetime:
        return knowledge_utc(value)


class KnowledgeVersions(BaseModel):
    items: list[KnowledgeVersion]


class PreviewChunk(BaseModel):
    chunk_id: UUID
    position: int
    section: str
    content: str
    blocked_for_public_use: bool


class PreviewIndex(BaseModel):
    model_id: str | None
    total_chunks: int
    indexed_chunks: int
    ready: bool


class KnowledgePreview(KnowledgeVersion):
    chunks: list[PreviewChunk]
    index: PreviewIndex
    blocked_for_public_use: bool


class PublicationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["review", "publish", "withdraw", "rollback"]
    expected_published_id: UUID | None = None

    @model_validator(mode="after")
    def check_expected_version(self) -> Self:
        active_specified = "expected_published_id" in self.model_fields_set
        if self.action == "publish":
            if not active_specified:
                raise ValueError("Publishing requires the expected active version")
        elif self.action == "rollback":
            if self.expected_published_id is None:
                raise ValueError("Rollback requires a currently active version")
        elif active_specified:
            raise ValueError("This action does not take an expected active version")
        return self


class PublicationResponse(BaseModel):
    document_id: UUID
    status: PublicationStatus


def knowledge_admin_routes(
    engine: Engine | None,
    identity: IdentityProvider,
    reviewers: Collection[UUID],
    index_model: Callable[[], str | None],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/admin/knowledge")
    user_from_credentials = authenticated_user(identity)
    allowed_reviewers = frozenset(reviewers)

    def reviewer(user_id: Annotated[UUID, Depends(user_from_credentials)]) -> UUID:
        if user_id not in allowed_reviewers:
            raise HTTPException(
                status_code=403, detail="需要知识审核权限", headers=NO_STORE
            )
        return user_id

    def unavailable() -> HTTPException:
        return HTTPException(
            status_code=503, detail="知识运营暂不可用", headers=NO_STORE
        )

    def not_found() -> HTTPException:
        return HTTPException(status_code=404, detail="知识版本不存在", headers=NO_STORE)

    def database() -> Engine:
        if engine is None:
            raise unavailable()
        return engine

    @router.get("")
    def list_versions(
        actor: Annotated[UUID, Depends(reviewer)],
        storage: Annotated[Engine, Depends(database)],
        response: Response,
        source_key: Annotated[str | None, Query(max_length=64)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 40,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ) -> KnowledgeVersions:
        docs = knowledge_documents.c
        query = select(knowledge_documents)
        if source_key is not None:
            query = query.where(docs.source_key == source_key)
        try:
            with storage.connect() as connection:
                rows = (
                    connection.execute(
                        query.order_by(docs.changed_at.desc(), docs.document_id)
                        .limit(limit)
                        .offset(offset)
                    )
                    .mappings()
                    .all()
                )
        except SQLAlchemyError:
            raise unavailable() from None
        response.headers.update(NO_STORE)
        return KnowledgeVersions(
            items=[KnowledgeVersion.model_validate(row) for row in rows]
        )

    @router.post("", status_code=201)
    def create_version(
        payload: KnowledgeDraft,
        actor: Annotated[UUID, Depends(reviewer)],
        storage: Annotated[Engine, Depends(database)],
        response: Response,
    ) -> PublicationResponse:
        try:
            document_id = import_draft(storage, payload, actor_id=actor)
        except KnowledgeConflict as error:
            raise HTTPException(
                status_code=409, detail=str(error), headers=NO_STORE
            ) from None
        except SQLAlchemyError:
            raise unavailable() from None
        response.headers.update(NO_STORE)
        return PublicationResponse(
            document_id=document_id, status=PublicationStatus.DRAFT
        )

    @router.get("/{document_id}")
    def preview_version(
        document_id: UUID,
        actor: Annotated[UUID, Depends(reviewer)],
        storage: Annotated[Engine, Depends(database)],
        response: Response,
    ) -> KnowledgePreview:
        chunks = knowledge_chunks.c
        try:
            with storage.connect() as connection:
                document = (
                    connection.execute(
                        select(knowledge_documents).where(
                            knowledge_documents.c.document_id == document_id
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if document is None:
                    raise not_found()
                rows = (
                    connection.execute(
                        select(knowledge_chunks)
                        .where(chunks.document_id == document_id)
                        .order_by(chunks.position)
                    )
                    .mappings()
                    .all()
                )
                index = index_coverage(connection, document_id, index_model())
        except SQLAlchemyError:
            raise unavailable() from None
        preview_chunks = [
            PreviewChunk.model_validate(
                {
                    **row,
                    "blocked_for_public_use": not allows_public_evidence(
                        row["section"],
                        row["content"],
                    ),
                }
            )
            for row in rows
        ]
        response.headers.update(NO_STORE)
        return KnowledgePreview(
            **KnowledgeVersion.model_validate(document).model_dump(),
            chunks=preview_chunks,
            blocked_for_public_use=(
                not allows_public_evidence(document["title"], document["source"])
                or any(chunk.blocked_for_public_use for chunk in preview_chunks)
            ),
            index=PreviewIndex(
                model_id=index.model_id,
                total_chunks=index.total_chunks,
                indexed_chunks=index.indexed_chunks,
                ready=index.ready,
            ),
        )

    @router.post("/{document_id}/actions")
    def apply_action(
        document_id: UUID,
        payload: PublicationRequest,
        actor: Annotated[UUID, Depends(reviewer)],
        storage: Annotated[Engine, Depends(database)],
        response: Response,
    ) -> PublicationResponse:
        model_id = index_model()
        check_index = (
            partial(require_ready_index, model_id=model_id)
            if model_id is not None
            else None
        )
        now = datetime.now(UTC)
        target = PUBLICATION_TARGETS.get(payload.action, PublicationStatus.PUBLISHED)
        try:
            if payload.action == "rollback":
                assert payload.expected_published_id is not None
                rollback_publication(
                    storage,
                    document_id,
                    payload.expected_published_id,
                    now,
                    actor_id=actor,
                    check_index=check_index,
                )
            else:
                change_status(
                    storage,
                    document_id,
                    target,
                    now,
                    actor_id=actor,
                    check_index=check_index,
                    expected_published_id=payload.expected_published_id,
                )
        except KnowledgeNotFound:
            raise not_found() from None
        except KnowledgeConflict as error:
            raise HTTPException(
                status_code=409, detail=str(error), headers=NO_STORE
            ) from None
        except SQLAlchemyError:
            raise unavailable() from None
        response.headers.update(NO_STORE)
        return PublicationResponse(document_id=document_id, status=target)

    return router
