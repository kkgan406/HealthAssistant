from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from opentelemetry.trace import Tracer
from pydantic import BaseModel, StringConstraints

from healthassist.http_auth import NO_STORE
from healthassist.navigation import (
    NavigationAction,
    NavigationDecision,
    RiskLevel,
    local_navigation,
)
from healthassist.query_limits import (
    RATE_LIMIT_RESPONSE,
    QueryQuota,
    require_public_quota,
)
from healthassist.telemetry import RISK_OPERATION, trace_step

DEMO_FALLBACK = "当前演示仅覆盖有限场景，现有信息不足以判断就医紧迫程度。"


class NavigationRequest(BaseModel):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]


class NavigationResponse(BaseModel):
    request_id: UUID
    status: NavigationAction | Literal["needs_clarification", "completed", "degraded"]
    risk_level: RiskLevel
    message: str
    missing_slots: list[str]
    citations: list[str]
    degraded: bool


def navigation_reply(
    request_id: UUID,
    message: str,
    response: Response,
    *,
    decision: NavigationDecision | None = None,
) -> NavigationResponse:
    response.headers.update({**NO_STORE, "X-Request-ID": str(request_id)})
    return NavigationResponse(
        request_id=request_id,
        status=decision.action if decision else "degraded",
        risk_level=decision.risk_level
        if decision
        else RiskLevel.INFORMATION_INSUFFICIENT,
        message=decision.guidance if decision else message,
        missing_slots=[],
        citations=[],
        degraded=decision is None or decision.action == "medication_consultation",
    )


def navigation_routes(tracer: Tracer, limiter: QueryQuota) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/navigation", responses={429: RATE_LIMIT_RESPONSE})
    def navigate(
        payload: NavigationRequest, request: Request, response: Response
    ) -> NavigationResponse:
        with trace_step(tracer, RISK_OPERATION):
            decision = local_navigation(payload.message)
        if decision is None:
            require_public_quota(limiter, request)
        return navigation_reply(uuid4(), DEMO_FALLBACK, response, decision=decision)

    return router
