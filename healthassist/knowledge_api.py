from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from opentelemetry.trace import Tracer
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from healthassist.http_auth import NO_STORE
from healthassist.knowledge import Audience
from healthassist.knowledge_answer import (
    MODELS_BYPASSED_MESSAGE,
    EvidenceSelector,
    GroundedAnswer,
    answer_from_evidence,
)
from healthassist.knowledge_search import (
    Evidence,
    EvidenceHit,
    get_evidence,
    load_visible,
    rebuild_evidence,
    search_knowledge,
)
from healthassist.knowledge_semantic import SemanticRetriever, SemanticUnavailable
from healthassist.model_control import ModelControl, ModelDisabled
from healthassist.navigation import NavigationAction, local_navigation
from healthassist.query_limits import (
    RATE_LIMIT_RESPONSE,
    QueryQuota,
    require_public_quota,
)
from healthassist.telemetry import KNOWLEDGE_OPERATION, RISK_OPERATION, trace_step


class KnowledgeSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    audience: Audience = Audience.GENERAL


class KnowledgeSearchResponse(BaseModel):
    status: (
        NavigationAction | Literal["success", "insufficient_evidence", "unavailable"]
    )
    evidence: list[EvidenceHit]
    message: str | None = None
    retrieval_mode: Literal["lexical", "semantic"] | None = None
    model_policy: Literal["bypassed"] | None = None


def gather_knowledge(
    engine: Engine,
    query: str,
    audience: Audience,
    semantic: SemanticRetriever | None,
    tracer: Tracer,
    *,
    model_control: ModelControl | None = None,
) -> KnowledgeSearchResponse:
    mode: Literal["semantic", "lexical"] = "lexical"
    model_policy: Literal["bypassed"] | None = None
    with trace_step(tracer, KNOWLEDGE_OPERATION):
        now = datetime.now(UTC)
        try:
            if semantic is not None:
                evidence = semantic.search(
                    engine, query, audience, now, tracer, model_control=model_control
                )
                mode = "semantic"
                if evidence:
                    scores = {hit.evidence_id: hit.score for hit in evidence}
                    visible = load_visible(
                        engine, list(scores), audience, datetime.now(UTC)
                    )
                    evidence = rebuild_evidence(scores, visible)
            else:
                evidence = search_knowledge(engine, query, audience, now)
        except ModelDisabled:
            model_policy = "bypassed"
            evidence = search_knowledge(engine, query, audience, now)
    if not evidence:
        return KnowledgeSearchResponse(
            status="insufficient_evidence",
            evidence=[],
            message="现有资料不足以提供参考证据。",
            retrieval_mode=mode,
            model_policy=model_policy,
        )
    return KnowledgeSearchResponse(
        status="success",
        evidence=evidence,
        retrieval_mode=mode,
        model_policy=model_policy,
    )


def ground_search_result(
    engine: Engine,
    result: KnowledgeSearchResponse,
    query: str,
    audience: Audience,
    selector: EvidenceSelector | None,
    tracer: Tracer,
    *,
    model_control: ModelControl | None = None,
) -> GroundedAnswer:
    if result.status != "success":
        return GroundedAnswer(
            status=result.status,
            message=result.message,
            retrieval_mode=result.retrieval_mode,
            model_policy=result.model_policy,
        )
    grounded = answer_from_evidence(
        engine,
        result.evidence,
        query,
        audience,
        None if result.model_policy == "bypassed" else selector,
        tracer,
        model_control=model_control,
    )
    grounded.retrieval_mode = result.retrieval_mode
    if result.model_policy == "bypassed":
        grounded.model_policy = "bypassed"
        if grounded.status == "success":
            grounded.status = "degraded"
            grounded.message = MODELS_BYPASSED_MESSAGE
    return grounded


def knowledge_routes(
    engine: Engine | None,
    tracer: Tracer,
    semantic: SemanticRetriever | None,
    selector: EvidenceSelector | None,
    limiter: QueryQuota,
    *,
    model_control: ModelControl | None = None,
) -> APIRouter:
    router = APIRouter()

    def unavailable() -> HTTPException:
        return HTTPException(
            status_code=503, detail="知识资料暂不可用", headers=NO_STORE
        )

    def unavailable_search(response: Response) -> KnowledgeSearchResponse:
        response.status_code = 503
        return KnowledgeSearchResponse(
            status="unavailable",
            evidence=[],
            message="当前无法获取知识资料，无法提供参考证据。",
        )

    def retrieve(
        payload: KnowledgeSearchRequest, request: Request, response: Response
    ) -> KnowledgeSearchResponse:
        response.headers.update(NO_STORE)
        with trace_step(tracer, RISK_OPERATION):
            decision = local_navigation(
                payload.query,
                special_audience=payload.audience
                in (Audience.CHILD, Audience.PREGNANCY),
            )
        if decision is not None:
            return KnowledgeSearchResponse(
                status=decision.action, evidence=[], message=decision.guidance
            )
        require_public_quota(limiter, request)
        if engine is None:
            return unavailable_search(response)
        try:
            return gather_knowledge(
                engine,
                payload.query,
                payload.audience,
                semantic,
                tracer,
                model_control=model_control,
            )
        except (SQLAlchemyError, SemanticUnavailable):
            return unavailable_search(response)

    @router.post(
        "/api/v1/knowledge/search",
        response_model_exclude_none=True,
        responses={429: RATE_LIMIT_RESPONSE},
    )
    def find_knowledge(
        payload: KnowledgeSearchRequest, request: Request, response: Response
    ) -> KnowledgeSearchResponse:
        return retrieve(payload, request, response)

    @router.post(
        "/api/v1/knowledge/answer",
        response_model_exclude_none=True,
        responses={429: RATE_LIMIT_RESPONSE},
    )
    def answer(
        payload: KnowledgeSearchRequest, request: Request, response: Response
    ) -> GroundedAnswer:
        result = retrieve(payload, request, response)
        if result.status != "success" or engine is None:
            return GroundedAnswer(
                status=result.status,
                message=result.message,
                retrieval_mode=result.retrieval_mode,
                model_policy=result.model_policy,
            )
        try:
            return ground_search_result(
                engine,
                result,
                payload.query,
                payload.audience,
                selector,
                tracer,
                model_control=model_control,
            )
        except SQLAlchemyError:
            fallback = unavailable_search(response)
            return GroundedAnswer(status="unavailable", message=fallback.message)

    @router.get(
        "/api/v1/evidence/{evidence_id}",
        response_model_exclude_none=True,
        responses={429: RATE_LIMIT_RESPONSE},
    )
    def evidence_detail(
        evidence_id: UUID,
        request: Request,
        response: Response,
        audience: Audience = Audience.GENERAL,
    ) -> Evidence:
        require_public_quota(limiter, request)
        if engine is None:
            raise unavailable()
        try:
            item = get_evidence(engine, evidence_id, audience, datetime.now(UTC))
        except SQLAlchemyError:
            raise unavailable() from None
        if item is None:
            raise HTTPException(
                status_code=404, detail="证据不存在或当前不可用", headers=NO_STORE
            )
        response.headers.update(NO_STORE)
        return item

    return router
