import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass
from threading import BoundedSemaphore
from time import monotonic
from typing import Annotated
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials
from opentelemetry.trace import Tracer
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.types import Message, Receive, Scope, Send

from healthassist.conversation_lookup import (
    CompoundLookupResult,
    ConversationLookup,
    LookupResult,
    LookupStatus,
    StoredCompoundLookup,
)
from healthassist.dialogue import (
    CompoundDispatch,
    DialogueTurn,
    LookupKind,
)
from healthassist.dialogue_checkpoint import DialogueResumeError
from healthassist.http_auth import NO_STORE, authenticated_user, bearer_scheme
from healthassist.identity import IdentityProvider
from healthassist.messages import (
    ConversationAdvanced,
    ConversationNotFound,
    HistoryMessage,
    IssueCategory,
    IssueChange,
    PreparedLookup,
    RatingChange,
    RatingValue,
    RequestIdConflict,
    TurnSubmission,
    complete_lookup,
    prepare_turn,
    read_message_history,
    save_turn_feedback,
)
from healthassist.navigation import NavigationDecision, USE_QUESTION, local_navigation
from healthassist.query_limits import (
    RATE_LIMIT_RESPONSE,
    QueryQuota,
    require_query_quota,
)
from healthassist.navigation_api import (
    NavigationRequest,
    NavigationResponse,
    navigation_reply,
)
from healthassist.telemetry import (
    DIALOGUE_OPERATION,
    RISK_OPERATION,
    observe_dialogue_result,
    observe_message_stream_error,
    trace_step,
)


class MessageRequest(NavigationRequest):
    request_id: UUID | None = None
    use_profile: StrictBool = False


class MessageResponse(NavigationResponse):
    thread_id: UUID
    route: LookupKind | None = None
    lookup: LookupResult | CompoundLookupResult | None = None
    rating_available: bool | None = None


class TurnRating(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: RatingValue


class TurnIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: IssueCategory


class HistoryResponse(BaseModel):
    items: list[HistoryMessage]


class RenderedMessage(JSONResponse):
    def __init__(self, body: MessageResponse, response: Response) -> None:
        super().__init__(
            body.model_dump(mode="json", exclude_none=True), headers=response.headers
        )
        self.dialogue_route = body.route or "none"
        self.dialogue_result = body.status


LOOKUP_MESSAGES: dict[LookupStatus, str] = {
    "denied": "当前订单授权不可用，无法返回购买记录。",
    "empty": "未查询到符合条件的本人订单。",
    "unavailable": "当前查询服务暂不可用。",
    "insufficient_evidence": "当前资料不足以提供有来源的回答。",
    "needs_clarification": "请在订单问题中补充购买日期或商品名称。",
    "unsupported": "此入口仅支持查询本人历史订单。",
    "degraded": "部分资料不可用，以下是仍可核对的证据。",
    "timeout": "当前查询已超时，可稍后重试。",
}
COMPOUND_MESSAGES = {
    "completed": "以下分别列出可查证的资料和购买记录。",
    "degraded": "部分查询未完成，以下是仍可核对的结果。",
    "unavailable": "当前无法提供可核对的资料或购买记录。",
}
MESSAGE_DEADLINE_SECONDS = 10.0
MESSAGE_WRITEBACK_RESERVE_SECONDS = 1.0
MESSAGE_WORKER_COUNT = 16
MESSAGE_EVENT_MEDIA_TYPE = "application/x-ndjson"


class MessageDeadlineExceeded(Exception):
    pass


@dataclass
class MessageBudget:
    deadline: float
    request_id: UUID | None = None

    def ensure_active(self) -> None:
        if monotonic() >= self.deadline:
            raise MessageDeadlineExceeded


class MessageDeadlineRoute(APIRoute):
    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await super().handle(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        budget = MessageBudget(
            state.get("request_started_at", monotonic()) + MESSAGE_DEADLINE_SECONDS
        )
        state["message_budget"] = budget
        timeout = asyncio.timeout(max(0, budget.deadline - monotonic()))

        async def send_response(message: Message) -> None:
            if message["type"] == "http.response.start":
                budget.ensure_active()
                # The budget ends at response generation, before network transmission.
                timeout.reschedule(None)
            await send(message)

        try:
            async with timeout:
                await super().handle(scope, receive, send_response)
        except (TimeoutError, MessageDeadlineExceeded) as error:
            if isinstance(error, TimeoutError) and not timeout.expired():
                raise
            headers = {**NO_STORE}
            if budget.request_id is not None:
                headers["X-Request-ID"] = str(budget.request_id)
            response = JSONResponse(
                {"detail": "会话处理超时，请使用同一请求 ID 重试。"},
                status_code=504,
                headers=headers,
            )
            await response(scope, receive, send)


class MessageWorkers:
    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(
            max_workers=MESSAGE_WORKER_COUNT, thread_name_prefix="message"
        )
        self._slots = BoundedSemaphore(MESSAGE_WORKER_COUNT)

    async def run(self, operation: Callable[[], RenderedMessage]) -> RenderedMessage:
        if not self._slots.acquire(blocking=False):
            raise HTTPException(
                status_code=503, detail="会话服务繁忙", headers=NO_STORE
            )
        try:
            future = self._pool.submit(copy_context().run, operation)
        except RuntimeError:
            self._slots.release()
            raise HTTPException(
                status_code=503, detail="会话服务暂不可用", headers=NO_STORE
            ) from None
        future.add_done_callback(lambda _: self._slots.release())
        return await asyncio.wrap_future(future)

    def close(self) -> None:
        self._pool.shutdown(cancel_futures=True)


class MessageEventResponse(StreamingResponse):
    def __init__(
        self,
        task: asyncio.Task[RenderedMessage],
        budget: MessageBudget,
        request_id: UUID,
    ) -> None:
        self.message_task = task
        super().__init__(
            self.events(budget),
            media_type=MESSAGE_EVENT_MEDIA_TYPE,
            headers={
                **NO_STORE,
                "X-Accel-Buffering": "no",
                "X-Request-ID": str(request_id),
                "Vary": "Accept",
            },
        )

    async def events(self, budget: MessageBudget) -> AsyncIterator[bytes]:
        yield b'{"type":"progress","stage":"lookup"}\n'
        try:
            async with asyncio.timeout(max(0, budget.deadline - monotonic())):
                rendered = await self.message_task
                budget.ensure_active()
        except (TimeoutError, MessageDeadlineExceeded):
            status = 504
        except HTTPException as error:
            status = error.status_code
        except Exception:
            status = 500
        else:
            observe_dialogue_result(rendered.dialogue_route, rendered.dialogue_result)
            yield b'{"type":"result","result":' + bytes(rendered.body) + b"}\n"
            return
        observe_message_stream_error(status)
        yield bytes(JSONResponse({"type": "error", "status": status}).body) + b"\n"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.message_task.cancel()
            await asyncio.gather(self.message_task, return_exceptions=True)


async def wait_for_message_lookup(
    operation: Callable[[Callable[[], None]], Awaitable[RenderedMessage]],
    budget: MessageBudget,
    request_id: UUID,
) -> RenderedMessage | MessageEventResponse:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    lookup_started = asyncio.create_task(started.wait())

    def notify_lookup() -> None:
        loop.call_soon_threadsafe(started.set)

    async def run() -> RenderedMessage:
        return await operation(notify_lookup)

    task = asyncio.create_task(run())
    try:
        done, _ = await asyncio.wait(
            (lookup_started, task), return_when=asyncio.FIRST_COMPLETED
        )
        if task in done:
            return task.result()
        budget.ensure_active()
        return MessageEventResponse(task, budget, request_id)
    except BaseException:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise
    finally:
        lookup_started.cancel()


@contextmanager
def message_transaction(engine: Engine, budget: MessageBudget) -> Iterator[Connection]:
    budget.ensure_active()
    with engine.begin() as connection:
        budget.ensure_active()
        yield connection
        budget.ensure_active()


def render_message(
    thread_id: UUID,
    result: NavigationResponse,
    response: Response,
    route: LookupKind | None = None,
    lookup: LookupResult | CompoundLookupResult | None = None,
    *,
    rating_available: bool | None = None,
) -> RenderedMessage:
    body = MessageResponse(
        thread_id=thread_id,
        route=route,
        lookup=lookup,
        rating_available=rating_available,
        **result.model_dump(),
    )
    return RenderedMessage(body, response)


def render_guidance(
    thread_id: UUID, request_id: UUID, decision: NavigationDecision, response: Response
) -> RenderedMessage:
    return render_message(
        thread_id,
        navigation_reply(request_id, "", response, decision=decision),
        response,
    )


def message_routes(
    engine: Engine | None,
    identity: IdentityProvider,
    cipher: Fernet | None,
    tracer: Tracer,
    lookups: ConversationLookup | None,
    workers: MessageWorkers,
    limiter: QueryQuota,
) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/conversations/{thread_id}/messages",
        route_class=MessageDeadlineRoute,
    )
    user_from_credentials = authenticated_user(identity)

    def unavailable() -> HTTPException:
        return HTTPException(
            status_code=503, detail="会话消息暂不可用", headers=NO_STORE
        )

    def not_found() -> HTTPException:
        return HTTPException(status_code=404, detail="会话不存在", headers=NO_STORE)

    @router.post(
        "",
        response_model=MessageResponse,
        responses={
            200: {
                "content": {MESSAGE_EVENT_MEDIA_TYPE: {"schema": {"type": "string"}}}
            },
            429: RATE_LIMIT_RESPONSE,
            504: {"description": "会话处理超过请求截止时间"},
        },
    )
    async def send_message(
        thread_id: UUID,
        payload: MessageRequest,
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
        ],
        request: Request,
        response: Response,
    ) -> Response:
        request_id = payload.request_id or uuid4()
        budget: MessageBudget = request.state.message_budget
        budget.request_id = request_id
        with trace_step(tracer, RISK_OPERATION):
            decision = local_navigation(payload.message)
        if decision is not None and (
            decision.action != "medication_consultation"
            or credentials is None
            or engine is None
            or cipher is None
        ):
            rendered = render_guidance(thread_id, request_id, decision, response)
        else:

            async def execute(
                on_lookup: Callable[[], None] | None = None,
            ) -> RenderedMessage:
                return await workers.run(
                    lambda: process_message(
                        thread_id,
                        payload,
                        credentials,
                        budget,
                        response,
                        decision,
                        request_id,
                        on_lookup,
                    )
                )

            if decision is None and MESSAGE_EVENT_MEDIA_TYPE in {
                value.strip().lower()
                for value in request.headers.get("accept", "").split(",")
            }:
                answer = await wait_for_message_lookup(execute, budget, request_id)
                if isinstance(answer, MessageEventResponse):
                    return answer
                rendered = answer
            else:
                rendered = await execute()
        rendered.headers["Vary"] = "Accept"
        observe_dialogue_result(rendered.dialogue_route, rendered.dialogue_result)
        return rendered

    def process_message(
        thread_id: UUID,
        payload: MessageRequest,
        credentials: HTTPAuthorizationCredentials | None,
        budget: MessageBudget,
        response: Response,
        decision: NavigationDecision | None,
        request_id: UUID,
        on_lookup: Callable[[], None] | None,
    ) -> RenderedMessage:
        budget.ensure_active()
        try:
            user_id = user_from_credentials(credentials)
        except HTTPException:
            if decision is not None:
                return render_guidance(thread_id, request_id, decision, response)
            raise
        budget.ensure_active()
        if engine is None or cipher is None:
            raise unavailable()
        if decision is None:
            require_query_quota(limiter, user_id)
        submission = TurnSubmission(
            user_id,
            thread_id,
            request_id,
            payload.message,
            payload.use_profile,
            medication_consultation=decision is not None,
        )
        try:
            with trace_step(tracer, DIALOGUE_OPERATION):
                with message_transaction(engine, budget) as connection:
                    prepared = prepare_turn(connection, cipher, submission)
                    if not isinstance(prepared, PreparedLookup):
                        budget.ensure_active()
                        return finalize_message(
                            connection, submission, prepared, response
                        )

                budget.ensure_active()
                dispatch = prepared.turn.dispatch
                if lookups is None or dispatch is None:
                    raise unavailable()
                tool_deadline = budget.deadline - MESSAGE_WRITEBACK_RESERVE_SECONDS
                if on_lookup is not None:
                    on_lookup()
                if isinstance(dispatch, CompoundDispatch):
                    lookup = lookups.execute_compound(
                        user_id,
                        thread_id,
                        request_id,
                        {"knowledge": dispatch.knowledge, "orders": dispatch.orders},
                        tool_deadline,
                        use_profile=submission.use_profile,
                    )
                else:
                    lookup = lookups.execute_single(
                        dispatch.kind,
                        user_id,
                        dispatch.question,
                        tool_deadline,
                        use_profile=submission.use_profile,
                    )

                with message_transaction(engine, budget) as connection:
                    turn = complete_lookup(
                        connection, cipher, submission, prepared, lookup, lookups
                    )
                    budget.ensure_active()
                    return finalize_message(connection, submission, turn, response)
        except ConversationNotFound:
            if decision is not None:
                return render_guidance(thread_id, request_id, decision, response)
            raise not_found() from None
        except ConversationAdvanced:
            raise HTTPException(
                status_code=409,
                detail="会话已有更新，请重新提交本轮消息",
                headers=NO_STORE,
            ) from None
        except RequestIdConflict:
            raise HTTPException(
                status_code=409,
                detail="请求 ID 已用于不同的消息或选项",
                headers=NO_STORE,
            ) from None
        except (SQLAlchemyError, InvalidToken, ValidationError, DialogueResumeError):
            if decision is not None:
                return render_guidance(thread_id, request_id, decision, response)
            raise unavailable() from None

    def finalize_message(
        connection: Connection,
        submission: TurnSubmission,
        turn: DialogueTurn,
        response: Response,
    ) -> RenderedMessage:
        result = navigation_reply(submission.request_id, turn.message, response)
        result.status = turn.status
        result.missing_slots = list(turn.checkpoint.missing_slots)
        result.degraded = turn.status in ("degraded", "medication_consultation")
        current = None
        if lookups is not None and turn.checkpoint.lookup is not None:
            if isinstance(turn.checkpoint.lookup, StoredCompoundLookup):
                current = lookups.current_compound(
                    connection, submission.user_id, turn.checkpoint.lookup
                )
                result.message = COMPOUND_MESSAGES[current.status]
                if turn.checkpoint.medication_question or USE_QUESTION.search(
                    submission.message
                ):
                    result.message += "服药问题请与医生或药师确认。"
                if current.status == "completed":
                    result.status = "completed"
            else:
                current = lookups.current_result(
                    connection, submission.user_id, turn.checkpoint.lookup
                )
                result.message = LOOKUP_MESSAGES.get(current.status, result.message)
                if current.status in ("completed", "empty"):
                    result.status = "completed"
                elif current.status == "needs_clarification":
                    result.status = "needs_clarification"
            result.degraded = result.status == "degraded"
        return render_message(
            submission.thread_id,
            result,
            response,
            turn.checkpoint.route,
            current,
            rating_available=True,
        )

    def persist_feedback(
        thread_id: UUID,
        request_id: UUID,
        user_id: UUID,
        change: RatingChange | IssueChange,
        unavailable_detail: str,
    ) -> None:
        failure = HTTPException(
            status_code=503, detail=unavailable_detail, headers=NO_STORE
        )
        if engine is None:
            raise failure
        try:
            with engine.begin() as connection:
                saved = save_turn_feedback(
                    connection, user_id, thread_id, request_id, change
                )
        except SQLAlchemyError:
            raise failure from None
        if not saved:
            raise HTTPException(
                status_code=404, detail="会话回复不存在", headers=NO_STORE
            )

    @router.put("/{request_id}/rating")
    def rate_turn(
        thread_id: UUID,
        request_id: UUID,
        payload: TurnRating,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        response: Response,
    ) -> TurnRating:
        persist_feedback(
            thread_id, request_id, user_id, {"rating": payload.rating}, "评价暂不可用"
        )
        response.headers.update(NO_STORE)
        return payload

    @router.put("/{request_id}/issue")
    def report_turn_issue(
        thread_id: UUID,
        request_id: UUID,
        payload: TurnIssue,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        response: Response,
    ) -> TurnIssue:
        persist_feedback(
            thread_id,
            request_id,
            user_id,
            {"issue_category": payload.category},
            "问题反馈暂不可用",
        )
        response.headers.update(NO_STORE)
        return payload

    @router.get("")
    def get_messages(
        thread_id: UUID,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        response: Response,
    ) -> HistoryResponse:
        if engine is None or cipher is None:
            raise unavailable()
        try:
            with engine.connect() as connection:
                items = read_message_history(connection, cipher, user_id, thread_id)
        except ConversationNotFound:
            raise not_found() from None
        except (SQLAlchemyError, InvalidToken):
            raise unavailable() from None
        response.headers.update(NO_STORE)
        return HistoryResponse(items=items)

    return router
