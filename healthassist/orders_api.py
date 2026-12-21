import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials
from opentelemetry.trace import Tracer
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from healthassist.consent import ConsentScope, ConsentState, read_consent
from healthassist.http_auth import NO_STORE, authenticated_user, bearer_scheme
from healthassist.identity import IdentityProvider
from healthassist.model_control import ModelControl, ModelDisabled
from healthassist.navigation import NavigationAction, local_navigation
from healthassist.query_limits import (
    RATE_LIMIT_RESPONSE,
    QueryQuota,
    require_query_quota,
)
from healthassist.order_planner import (
    OrderPlanner,
    OrderPlannerInvalid,
    OrderPlannerTimeout,
    OrderPlannerUnavailable,
    parse_proposal,
)
from healthassist.orders import (
    OrderAccessDenied,
    PurchaseItem,
    order_consent,
    read_order_page,
)
from healthassist.orders_query import (
    MAX_ORDER_ITEMS,
    OrderFilters,
    OrderPeriod,
    OrderPlan,
    decode_cursor,
    encode_cursor,
    order_timezone,
    resolve_window,
)
from healthassist.telemetry import (
    ORDERS_OPERATION,
    ORDER_PLANNER_OPERATION,
    RISK_OPERATION,
    trace_step,
)

OrderTimezone = Annotated[str, Field(min_length=1, max_length=128)]
OrderPageSize = Annotated[int, Field(ge=1, le=MAX_ORDER_ITEMS)]


class OrdersResponse(BaseModel):
    items: list[PurchaseItem]
    next_cursor: str | None = None


class OrderQuery(OrderFilters):
    timezone: OrderTimezone = "UTC"
    limit: OrderPageSize = MAX_ORDER_ITEMS
    cursor: Annotated[str, Field(min_length=1, max_length=256)] | None = None

    def plan(self, now: datetime, user_id: UUID) -> tuple[OrderPlan, str]:
        window = resolve_window(
            self.period, self.timezone, self.date_from, self.date_to, now
        )
        filters = [
            user_id.hex,
            self.period.value,
            self.timezone,
            self.product,
            self.status,
            self.date_from.isoformat() if self.date_from else None,
            self.date_to.isoformat() if self.date_to else None,
        ]
        if self.period is OrderPeriod.LAST_MONTH:
            filters.append(window.start.isoformat())
        scope = sha256(json.dumps(filters).encode()).hexdigest()[:24]
        position = decode_cursor(self.cursor, scope, window) if self.cursor else None
        return OrderPlan(window, self.product, self.status, self.limit, position), scope


class NaturalOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    timezone: OrderTimezone = "UTC"
    limit: OrderPageSize = MAX_ORDER_ITEMS


class NaturalOrdersResponse(OrdersResponse):
    status: (
        NavigationAction
        | Literal["completed", "empty", "needs_clarification", "unsupported"]
    )
    filters: OrderQuery | None = None
    message: str | None = None


@dataclass(frozen=True)
class OrderOperations:
    recent: Callable[[UUID, OrderQuery], OrdersResponse]
    natural: Callable[[UUID, NaturalOrderRequest, float | None], NaturalOrdersResponse]


def order_operations(
    consent_engine: Engine | None,
    order_engine: Engine | None,
    tracer: Tracer,
    planner: OrderPlanner | None,
    clock: Callable[[], datetime],
    *,
    model_control: ModelControl | None = None,
) -> OrderOperations:

    def unavailable() -> HTTPException:
        return HTTPException(status_code=503, detail="订单暂不可用", headers=NO_STORE)

    @contextmanager
    def authorized_orders(user_id: UUID) -> Iterator[Callable[[], None]]:
        def current_consent() -> ConsentState:
            if consent_engine is None:
                raise unavailable()
            with consent_engine.connect() as connection:
                return read_consent(
                    connection, user_id, ConsentScope.ORDER_PERSONALIZATION
                )

        try:
            with order_consent(current_consent) as check_version:
                yield check_version
        except OrderAccessDenied:
            raise HTTPException(
                status_code=403, detail="需要有效的订单授权", headers=NO_STORE
            ) from None
        except SQLAlchemyError:
            raise unavailable() from None

    def execute_query(
        user_id: UUID, filters: OrderQuery, now: datetime, model_proposed: bool = False
    ) -> OrdersResponse:
        try:
            plan, scope = filters.plan(now, user_id)
        except ValueError:
            if model_proposed:
                raise OrderPlannerInvalid from None
            raise HTTPException(
                status_code=422, detail="订单查询参数有误", headers=NO_STORE
            ) from None
        if order_engine is None:
            raise unavailable()
        with trace_step(tracer, ORDERS_OPERATION):
            page = read_order_page(order_engine, user_id, plan)
        cursor = (
            encode_cursor(page.next_position, scope) if page.next_position else None
        )
        return OrdersResponse(items=page.items, next_cursor=cursor)

    def recent_orders(
        user_id: UUID,
        filters: OrderQuery,
    ) -> OrdersResponse:
        with authorized_orders(user_id):
            return execute_query(user_id, filters, clock())

    def query_orders(
        user_id: UUID,
        payload: NaturalOrderRequest,
        deadline: float | None,
    ) -> NaturalOrdersResponse:
        try:
            now = clock()
            with authorized_orders(user_id) as check_version:
                if planner is None:
                    raise OrderPlannerUnavailable
                if deadline is not None and monotonic() >= deadline:
                    raise OrderPlannerTimeout
                try:
                    local_date = now.astimezone(order_timezone(payload.timezone)).date()
                except ValueError:
                    raise HTTPException(
                        status_code=422, detail="订单时区有误", headers=NO_STORE
                    ) from None
                check_model = (
                    model_control.admit() if model_control is not None else None
                )
                if deadline is not None and monotonic() >= deadline:
                    raise OrderPlannerTimeout
                with trace_step(tracer, ORDER_PLANNER_OPERATION):
                    raw_proposal = planner.propose(payload.question, local_date)
                    if check_model is not None:
                        check_model()
                    proposal = parse_proposal(raw_proposal)
                if deadline is not None and monotonic() >= deadline:
                    raise OrderPlannerTimeout
                if proposal.filters is None:
                    if proposal.outcome == "needs_clarification":
                        return NaturalOrdersResponse(
                            status="needs_clarification",
                            items=[],
                            message="请补充要查询的购买日期或商品名称。",
                        )
                    return NaturalOrdersResponse(
                        status="unsupported",
                        items=[],
                        message="此入口仅支持查询本人历史订单。",
                    )
                check_version()
                if check_model is not None:
                    check_model()
                if deadline is not None and monotonic() >= deadline:
                    raise OrderPlannerTimeout
                filters = OrderQuery(
                    **proposal.filters.model_dump(),
                    timezone=payload.timezone,
                    limit=payload.limit,
                )
                page = execute_query(user_id, filters, now, model_proposed=True)
                if check_model is not None:
                    check_model()
                return NaturalOrdersResponse(
                    status="completed" if page.items else "empty",
                    filters=filters,
                    items=page.items,
                    next_cursor=page.next_cursor,
                )
        except OrderPlannerInvalid:
            raise HTTPException(
                status_code=502, detail="订单规划结果不可用", headers=NO_STORE
            ) from None
        except OrderPlannerTimeout:
            raise HTTPException(
                status_code=504, detail="订单规划超时", headers=NO_STORE
            ) from None
        except OrderPlannerUnavailable:
            raise HTTPException(
                status_code=503, detail="订单规划服务暂不可用", headers=NO_STORE
            ) from None
        except ModelDisabled:
            raise HTTPException(
                status_code=503,
                detail="自然语言订单查询暂不可用，可使用结构化筛选。",
                headers=NO_STORE,
            ) from None

    return OrderOperations(recent_orders, query_orders)


def order_routes(
    identity: IdentityProvider,
    tracer: Tracer,
    operations: OrderOperations,
    limiter: QueryQuota,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/orders")
    user_from_credentials = authenticated_user(identity)

    @router.get(
        "", response_model_exclude_none=True, responses={429: RATE_LIMIT_RESPONSE}
    )
    def recent_orders(
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        filters: Annotated[OrderQuery, Query()],
        response: Response,
    ) -> OrdersResponse:
        require_query_quota(limiter, user_id)
        response.headers.update(NO_STORE)
        return operations.recent(user_id, filters)

    @router.post(
        "/query", response_model_exclude_none=True, responses={429: RATE_LIMIT_RESPONSE}
    )
    def query_orders(
        payload: NaturalOrderRequest,
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
        ],
        response: Response,
    ) -> NaturalOrdersResponse:
        response.headers.update(NO_STORE)
        with trace_step(tracer, RISK_OPERATION):
            decision = local_navigation(payload.question)
        if decision is not None:
            return NaturalOrdersResponse(
                status=decision.action, items=[], message=decision.guidance
            )
        user_id = user_from_credentials(credentials)
        require_query_quota(limiter, user_id)
        return operations.natural(user_id, payload, None)

    return router
