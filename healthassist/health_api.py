import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, Table, false, select
from sqlalchemy.exc import SQLAlchemyError

from healthassist.consent import consent_events, consents
from healthassist.conversations import conversations
from healthassist.http_auth import NO_STORE
from healthassist.knowledge import (
    knowledge_admin_events,
    knowledge_chunks,
    knowledge_documents,
)
from healthassist.knowledge_semantic import knowledge_embeddings
from healthassist.messages import conversation_turns
from healthassist.model_control import model_control, model_control_events
from healthassist.operations_metrics import LIVENESS_ROUTE, READINESS_ROUTE
from healthassist.orders import order_items, orders, products
from healthassist.profiles import user_profiles
from healthassist.query_limits import query_quotas

APPLICATION_TABLES = (
    conversations,
    conversation_turns,
    consents,
    consent_events,
    user_profiles,
    knowledge_documents,
    knowledge_chunks,
    knowledge_admin_events,
    model_control,
    model_control_events,
)
ORDER_TABLES = (orders, order_items, products)
READINESS_TIMEOUT_SECONDS = 1.5


def _check_tables(engine: Engine, tables: tuple[Table, ...]) -> None:
    with engine.connect() as connection:
        if engine.dialect.name == "postgresql":
            connection.exec_driver_sql("SET LOCAL statement_timeout = '1s'")
        for table in tables:
            # Resolve columns and permissions without returning business records.
            connection.execute(select(table).where(false())).close()


def health_routes(
    engine: Engine | None,
    order_engine: Engine | None,
    *,
    semantic_enabled: bool,
    shared_quota_enabled: bool,
) -> APIRouter:
    router = APIRouter(include_in_schema=False)
    application_tables = APPLICATION_TABLES
    if semantic_enabled:
        application_tables += (knowledge_embeddings,)
    if shared_quota_enabled:
        application_tables += (query_quotas,)
    pending_check: asyncio.Task[bool] | None = None

    def check_dependencies() -> bool:
        try:
            if engine is not None:
                _check_tables(engine, application_tables)
            if order_engine is not None:
                _check_tables(order_engine, ORDER_TABLES)
        except SQLAlchemyError:
            return False
        return True

    @router.get(LIVENESS_ROUTE)
    async def live() -> JSONResponse:
        return JSONResponse({"status": "live"}, headers=NO_STORE)

    @router.get(READINESS_ROUTE)
    async def ready() -> JSONResponse:
        nonlocal pending_check
        if pending_check is None or pending_check.done():
            pending_check = asyncio.create_task(asyncio.to_thread(check_dependencies))
        try:
            # An expired HTTP request must not start more database work while
            # the driver is still finishing the same check.
            available = await asyncio.wait_for(
                asyncio.shield(pending_check), timeout=READINESS_TIMEOUT_SECONDS
            )
        except TimeoutError:
            available = False
        if available:
            return JSONResponse({"status": "ready"}, headers=NO_STORE)
        return JSONResponse({"status": "not_ready"}, status_code=503, headers=NO_STORE)

    return router
