from collections.abc import AsyncIterator, Callable, Collection, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from os import environ
from uuid import UUID

from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine

from healthassist.consent_api import consent_routes
from healthassist.conversation_lookup import ConversationLookup
from healthassist.conversations import conversation_routes
from healthassist.health_api import health_routes
from healthassist.handoff import HandoffProvider, handoff_routes
from healthassist.identity import DemoIdentity, IdentityProvider
from healthassist.knowledge_admin_api import knowledge_admin_routes
from healthassist.knowledge_answer import EvidenceSelector, configured_selector
from healthassist.knowledge_api import knowledge_routes
from healthassist.knowledge_models import configured_semantic
from healthassist.knowledge_semantic import SemanticRetriever
from healthassist.messages_api import MessageWorkers, message_routes
from healthassist.model_control import ModelControl
from healthassist.navigation_api import navigation_routes
from healthassist.operations_api import operations_routes
from healthassist.operations_metrics import OperationalMetrics
from healthassist.order_planner import OrderPlanner, configured_order_planner
from healthassist.orders import create_order_engine
from healthassist.orders_api import order_operations, order_routes
from healthassist.platform_identity import configured_identity
from healthassist.profile_api import profile_routes
from healthassist.query_limits import (
    PostgresQueryRateLimiter,
    QueryQuota,
    configured_query_quota,
)
from healthassist.telemetry import TraceMiddleware, create_tracer


async def invalid_request(
    request: Request, error: RequestValidationError
) -> JSONResponse:
    # Return a fixed error body so validation never echoes submitted health text.
    return JSONResponse(
        {"detail": "请求参数有误"},
        status_code=422,
        headers={"Cache-Control": "no-store"},
    )


def create_app(
    *,
    database_url: str | None = None,
    identity: IdentityProvider | None = None,
    order_database_url: str | None = None,
    message_key: str | bytes | None = None,
    profile_key: str | bytes | None = None,
    knowledge_reviewers: Collection[UUID] = (),
    operations_admins: Collection[UUID] = (),
    metrics_readers: Collection[UUID] = (),
    order_planner: OrderPlanner | None = None,
    knowledge_semantic: SemanticRetriever | None = None,
    evidence_selector: EvidenceSelector | None = None,
    order_clock: Callable[[], datetime] | None = None,
    query_limiter: QueryQuota | None = None,
    query_limit_settings: Mapping[str, str] | None = None,
    handoff_provider: HandoffProvider | None = None,
) -> FastAPI:
    engine = create_engine(database_url, pool_pre_ping=True) if database_url else None
    limiter = query_limiter or configured_query_quota(
        query_limit_settings or {}, engine
    )
    order_engine = (
        create_order_engine(order_database_url) if order_database_url else None
    )
    message_cipher = Fernet(message_key) if message_key else None
    profile_cipher = Fernet(profile_key) if profile_key else None
    metrics = OperationalMetrics()
    model_control = ModelControl(engine) if engine is not None else None
    tracer = create_tracer(metrics)
    message_workers = MessageWorkers()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            message_workers.close()
            if lookups is not None:
                lookups.close()
            if engine is not None:
                engine.dispose()
            if order_engine is not None:
                order_engine.dispose()

    application = FastAPI(title="智康助手", lifespan=lifespan)
    application.add_middleware(TraceMiddleware, tracer=tracer)
    application.exception_handler(RequestValidationError)(invalid_request)
    application.include_router(
        health_routes(
            engine,
            order_engine,
            semantic_enabled=knowledge_semantic is not None,
            shared_quota_enabled=isinstance(limiter, PostgresQueryRateLimiter),
        )
    )
    application.include_router(navigation_routes(tracer, limiter))
    application.include_router(
        knowledge_routes(
            engine,
            tracer,
            knowledge_semantic,
            evidence_selector,
            limiter,
            model_control=model_control,
        )
    )
    request_identity = identity or DemoIdentity({})
    application.include_router(
        operations_routes(
            engine,
            request_identity,
            operations_admins,
            metrics,
            model_control,
            metrics_readers,
        )
    )
    application.include_router(
        knowledge_admin_routes(
            engine,
            request_identity,
            knowledge_reviewers,
            lambda: (
                knowledge_semantic.embedder.model_id
                if knowledge_semantic is not None
                else None
            ),
        )
    )
    orders = order_operations(
        engine,
        order_engine,
        tracer,
        order_planner,
        order_clock or (lambda: datetime.now(UTC)),
        model_control=model_control,
    )
    lookups = (
        ConversationLookup(
            engine,
            orders,
            knowledge_semantic,
            evidence_selector,
            tracer,
            profile_cipher=profile_cipher,
            model_control=model_control,
        )
        if engine is not None
        else None
    )
    application.include_router(conversation_routes(engine, request_identity))
    application.include_router(
        message_routes(
            engine,
            request_identity,
            message_cipher,
            tracer,
            lookups,
            message_workers,
            limiter,
        )
    )
    application.include_router(consent_routes(engine, request_identity))
    application.include_router(
        handoff_routes(engine, message_cipher, request_identity, handoff_provider)
    )
    application.include_router(profile_routes(engine, request_identity, profile_cipher))
    application.include_router(order_routes(request_identity, tracer, orders, limiter))
    return application


def configured_subjects(variable: str) -> tuple[UUID, ...]:
    return tuple(
        UUID(value.strip())
        for value in environ.get(variable, "").split(",")
        if value.strip()
    )


app = create_app(
    database_url=environ.get("HEALTHASSIST_DATABASE_URL"),
    identity=configured_identity(environ),
    order_database_url=environ.get("HEALTHASSIST_ORDER_DATABASE_URL"),
    message_key=environ.get("HEALTHASSIST_MESSAGE_KEY"),
    profile_key=environ.get("HEALTHASSIST_PROFILE_KEY"),
    knowledge_reviewers=configured_subjects("HEALTHASSIST_KNOWLEDGE_REVIEWER_IDS"),
    operations_admins=configured_subjects("HEALTHASSIST_OPERATIONS_ADMIN_IDS"),
    metrics_readers=configured_subjects("HEALTHASSIST_METRICS_READER_IDS"),
    order_planner=configured_order_planner(environ),
    knowledge_semantic=configured_semantic(environ),
    evidence_selector=configured_selector(environ),
    query_limit_settings=environ,
)
