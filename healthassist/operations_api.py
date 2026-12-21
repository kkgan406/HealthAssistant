from collections.abc import Collection
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError

from healthassist.http_auth import NO_STORE, authenticated_user
from healthassist.identity import IdentityProvider
from healthassist.knowledge import knowledge_admin_events, knowledge_utc
from healthassist.model_control import (
    ModelControl,
    ModelControlConflict,
    ModelControlState,
    model_control_events,
)
from healthassist.operations_metrics import (
    AUDIT_ROUTE,
    METRICS_ROUTE,
    MODEL_CONTROL_EVENTS_ROUTE,
    MODEL_CONTROL_ROUTE,
    PROMETHEUS_ROUTE,
    MetricsSnapshot,
    OperationalMetrics,
)


class KnowledgeAuditEvent(BaseModel):
    event_id: int
    actor_id: UUID | None
    action: Literal["import", "review", "publish", "withdraw", "rollback"]
    document_id: UUID
    related_document_id: UUID | None
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def timestamp_in_utc(cls, value: datetime) -> datetime:
        return knowledge_utc(value)


class KnowledgeAuditPage(BaseModel):
    items: list[KnowledgeAuditEvent]
    next_before_event_id: int | None


class ModelControlUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool
    expected_version: Annotated[int, Field(strict=True, ge=0, le=2_147_483_646)]


class ModelControlEvent(BaseModel):
    version: int
    enabled: bool
    actor_id: UUID
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def timestamp_in_utc(cls, value: datetime) -> datetime:
        return knowledge_utc(value)


class ModelControlPage(BaseModel):
    items: list[ModelControlEvent]
    next_before_version: int | None


def operations_routes(
    engine: Engine | None,
    identity: IdentityProvider,
    admins: Collection[UUID],
    metrics: OperationalMetrics,
    model_control: ModelControl | None,
    metrics_readers: Collection[UUID],
) -> APIRouter:
    router = APIRouter()
    user_from_credentials = authenticated_user(identity)
    allowed_admins = frozenset(admins)
    allowed_readers = frozenset(metrics_readers)

    def operator(user_id: Annotated[UUID, Depends(user_from_credentials)]) -> UUID:
        if user_id not in allowed_admins:
            raise HTTPException(
                status_code=403, detail="需要运营管理权限", headers=NO_STORE
            )
        return user_id

    admin_required = [Depends(operator)]

    @router.get(METRICS_ROUTE, dependencies=admin_required)
    def read_metrics(response: Response) -> MetricsSnapshot:
        response.headers.update(NO_STORE)
        return metrics.snapshot()

    @router.get(PROMETHEUS_ROUTE, response_class=PlainTextResponse)
    def scrape_metrics(
        user_id: Annotated[UUID, Depends(user_from_credentials)],
    ) -> PlainTextResponse:
        if user_id not in allowed_readers:
            raise HTTPException(
                status_code=403, detail="需要指标采集权限", headers=NO_STORE
            )
        return PlainTextResponse(
            metrics.prometheus_text(),
            headers={
                **NO_STORE,
                "Content-Type": "text/plain; version=0.0.4; charset=utf-8",
            },
        )

    def control_unavailable() -> HTTPException:
        return HTTPException(
            status_code=503, detail="模型控制暂不可用", headers=NO_STORE
        )

    @router.get(MODEL_CONTROL_ROUTE, dependencies=admin_required)
    def read_model_control(response: Response) -> ModelControlState:
        if model_control is None:
            raise control_unavailable()
        try:
            state = model_control.state()
        except SQLAlchemyError:
            raise control_unavailable() from None
        response.headers.update(NO_STORE)
        return state

    @router.put(MODEL_CONTROL_ROUTE)
    def change_model_control(
        payload: ModelControlUpdate,
        actor_id: Annotated[UUID, Depends(operator)],
        response: Response,
    ) -> ModelControlState:
        if model_control is None:
            raise control_unavailable()
        try:
            state = model_control.change(
                payload.enabled, payload.expected_version, actor_id
            )
        except ModelControlConflict:
            raise HTTPException(
                status_code=409,
                detail="模型控制版本已变更，请重新读取",
                headers=NO_STORE,
            ) from None
        except SQLAlchemyError:
            raise control_unavailable() from None
        response.headers.update(NO_STORE)
        return state

    @router.get(MODEL_CONTROL_EVENTS_ROUTE, dependencies=admin_required)
    def read_model_control_events(
        response: Response,
        before_version: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 40,
    ) -> ModelControlPage:
        if engine is None:
            raise control_unavailable()
        events = model_control_events.c
        query = select(model_control_events)
        if before_version is not None:
            query = query.where(events.version < before_version)
        try:
            with engine.connect() as connection:
                rows = (
                    connection.execute(
                        query.order_by(events.version.desc()).limit(limit + 1)
                    )
                    .mappings()
                    .all()
                )
        except SQLAlchemyError:
            raise control_unavailable() from None
        items = [ModelControlEvent.model_validate(row) for row in rows[:limit]]
        response.headers.update(NO_STORE)
        return ModelControlPage(
            items=items,
            next_before_version=items[-1].version if len(rows) > limit else None,
        )

    @router.get(AUDIT_ROUTE, dependencies=admin_required)
    def read_knowledge_audit(
        response: Response,
        document_id: UUID | None = None,
        before_event_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 40,
    ) -> KnowledgeAuditPage:
        unavailable = HTTPException(
            status_code=503, detail="知识审计暂不可用", headers=NO_STORE
        )
        if engine is None:
            raise unavailable
        events = knowledge_admin_events.c
        query = select(
            events.event_id,
            events.actor_id,
            events.action,
            events.document_id,
            events.related_document_id,
            events.created_at,
        )
        if document_id is not None:
            query = query.where(events.document_id == document_id)
        if before_event_id is not None:
            query = query.where(events.event_id < before_event_id)
        try:
            with engine.connect() as connection:
                rows = (
                    connection.execute(
                        query.order_by(events.event_id.desc()).limit(limit + 1)
                    )
                    .mappings()
                    .all()
                )
        except SQLAlchemyError:
            raise unavailable from None
        items = [KnowledgeAuditEvent.model_validate(row) for row in rows[:limit]]
        response.headers.update(NO_STORE)
        return KnowledgeAuditPage(
            items=items,
            next_before_event_id=items[-1].event_id if len(rows) > limit else None,
        )

    return router
