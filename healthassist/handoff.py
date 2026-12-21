from datetime import UTC, datetime
from typing import Annotated, Literal, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    ValidationError,
)
from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError

from healthassist.conversation_lookup import StoredCompoundLookup
from healthassist.conversations import conversations
from healthassist.dialogue import DialogueCheckpoint
from healthassist.http_auth import NO_STORE, authenticated_user
from healthassist.identity import IdentityProvider
from healthassist.knowledge import Audience
from healthassist.knowledge_search import EVIDENCE_LIMIT, load_visible_on_connection
from healthassist.messages import conversation_turns

SUMMARIES = {
    "knowledge": "用户希望人工协助处理本轮知识咨询。",
    "orders": "用户希望人工协助核对本人订单查询。",
    "compound": "用户希望人工协助处理本轮知识与订单查询。",
}


class HandoffSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(min_length=1, max_length=160)]
    source: Annotated[str, Field(min_length=1, max_length=160)]
    version: Annotated[str, Field(min_length=1, max_length=64)]


class HandoffSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(min_length=1, max_length=160)]
    sources: Annotated[list[HandoffSource], Field(max_length=EVIDENCE_LIMIT)]


class HandoffPreview(BaseModel):
    status: Literal["available", "unavailable"]
    summary: HandoffSummary | None = None


class HandoffConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: StrictBool
    summary: HandoffSummary


class HandoffReceipt(BaseModel):
    ticket_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
    status: Literal["queued", "accepted"]


class HandoffUnavailable(Exception):
    pass


class HandoffProvider(Protocol):
    def submit(self, key: UUID, summary: HandoffSummary) -> HandoffReceipt:
        """Deduplicate by key and return a receipt issued by the support system."""
        ...


def build_handoff_summary(
    checkpoint: DialogueCheckpoint, sources: list[HandoffSource]
) -> HandoffSummary:
    return HandoffSummary(
        text=SUMMARIES.get(checkpoint.route or "", "用户希望人工协助处理本轮咨询。"),
        sources=sources,
    )


def public_source_ids(checkpoint: DialogueCheckpoint) -> list[UUID]:
    if checkpoint.use_profile or checkpoint.lookup is None:
        return []
    stored = checkpoint.lookup
    branches = (
        [branch.lookup for branch in stored.branches]
        if isinstance(stored, StoredCompoundLookup)
        else [stored]
    )
    return list(
        dict.fromkeys(
            hit.evidence_id
            for branch in branches
            if branch.result.kind == "knowledge" and branch.knowledge_profile is None
            for hit in branch.result.evidence
            if hit.audience == Audience.GENERAL
        )
    )[:EVIDENCE_LIMIT]


def handoff_routes(
    engine: Engine | None,
    cipher: Fernet | None,
    identity: IdentityProvider,
    provider: HandoffProvider | None,
) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/conversations/{thread_id}/messages/{request_id}/handoff"
    )
    user_from_credentials = authenticated_user(identity)

    def read_summary(
        user_id: UUID, thread_id: UUID, request_id: UUID
    ) -> HandoffSummary | None:
        unavailable = HTTPException(
            status_code=503, detail="交接摘要暂不可用", headers=NO_STORE
        )
        if engine is None:
            raise unavailable
        turns = conversation_turns.c
        try:
            with engine.connect() as connection:
                row = connection.execute(
                    select(turns.dialogue_checkpoint)
                    .select_from(conversation_turns.join(conversations))
                    .where(
                        turns.thread_id == thread_id,
                        turns.request_id == request_id,
                        conversations.c.user_id == user_id,
                    )
                ).one_or_none()
                if row is None:
                    raise HTTPException(
                        status_code=404, detail="会话回复不存在", headers=NO_STORE
                    )
                if provider is None:
                    return None
                checkpoint = DialogueCheckpoint()
                if row[0] is not None:
                    if cipher is None:
                        raise unavailable
                    checkpoint = DialogueCheckpoint.model_validate_json(
                        cipher.decrypt(row[0])
                    )
                source_ids = public_source_ids(checkpoint)
                visible = (
                    load_visible_on_connection(
                        connection, source_ids, Audience.GENERAL, datetime.now(UTC)
                    )
                    if source_ids
                    else {}
                )
                sources: list[HandoffSource] = []
                for source_id in source_ids:
                    fields = visible.get(source_id)
                    if fields is None:
                        continue
                    source = HandoffSource.model_validate(
                        {key: fields[key] for key in ("title", "source", "version")}
                    )
                    if source not in sources:
                        sources.append(source)
                return build_handoff_summary(checkpoint, sources)
        except (SQLAlchemyError, InvalidToken, ValidationError):
            raise unavailable from None

    @router.get("")
    def preview_handoff(
        thread_id: UUID,
        request_id: UUID,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        response: Response,
    ) -> HandoffPreview:
        summary = read_summary(user_id, thread_id, request_id)
        response.headers.update(NO_STORE)
        return HandoffPreview(
            status="available" if summary is not None else "unavailable",
            summary=summary,
        )

    @router.post("")
    def submit_handoff(
        thread_id: UUID,
        request_id: UUID,
        payload: HandoffConfirmation,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        response: Response,
    ) -> HandoffReceipt:
        if not payload.confirmed:
            raise HTTPException(
                status_code=422, detail="请确认交接内容", headers=NO_STORE
            )
        summary = read_summary(user_id, thread_id, request_id)
        if provider is None or summary is None:
            raise HTTPException(
                status_code=503, detail="人工客服暂未接入", headers=NO_STORE
            )
        if payload.summary != summary:
            raise HTTPException(
                status_code=409, detail="交接内容已有更新，请重新确认", headers=NO_STORE
            )
        key = uuid5(
            NAMESPACE_URL,
            f"healthassist/handoff/{thread_id}/{request_id}/{summary.model_dump_json()}",
        )
        try:
            receipt = provider.submit(key, summary)
        except HandoffUnavailable:
            raise HTTPException(
                status_code=503, detail="人工客服暂不可用", headers=NO_STORE
            ) from None
        response.headers.update(NO_STORE)
        return receipt

    return router
