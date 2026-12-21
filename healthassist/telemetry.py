import json
import logging
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from time import monotonic

from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace import SpanKind, StatusCode, Tracer, get_current_span
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from healthassist.http_auth import NO_STORE
from healthassist.operations_metrics import OperationalMetrics

TRACE_LOGGER_NAME = "uvicorn.error.healthassist.trace"
HTTP_OPERATION = "http.request"
RISK_OPERATION = "risk.check"
ORDERS_OPERATION = "orders.read"
ORDER_PLANNER_OPERATION = "orders.plan"
KNOWLEDGE_OPERATION = "knowledge.search"
EMBEDDING_OPERATION = "knowledge.embed"
RERANK_OPERATION = "knowledge.rerank"
ANSWER_SELECT_OPERATION = "knowledge.answer.select"
DIALOGUE_OPERATION = "dialogue.turn"
COMPOUND_KNOWLEDGE_OPERATION = "compound.knowledge"
COMPOUND_ORDERS_OPERATION = "compound.orders"
HTTP_METHODS = (
    "GET",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "HEAD",
    "OPTIONS",
    "TRACE",
    "CONNECT",
)
TRACE_OPERATIONS = {
    HTTP_OPERATION,
    RISK_OPERATION,
    ORDERS_OPERATION,
    ORDER_PLANNER_OPERATION,
    KNOWLEDGE_OPERATION,
    EMBEDDING_OPERATION,
    RERANK_OPERATION,
    ANSWER_SELECT_OPERATION,
    DIALOGUE_OPERATION,
    COMPOUND_KNOWLEDGE_OPERATION,
    COMPOUND_ORDERS_OPERATION,
}
logger = logging.getLogger(TRACE_LOGGER_NAME)


def safe_trace_attributes(attributes: Mapping[str, object]) -> dict[str, object]:
    fields: dict[str, object] = {}
    if "http.request.method" in attributes:
        method = attributes["http.request.method"]
        fields["http.request.method"] = method if method in HTTP_METHODS else "OTHER"
    route = attributes.get("http.route")
    if isinstance(route, str):
        fields["http.route"] = route
    status = attributes.get("http.response.status_code")
    if type(status) is int and 100 <= status <= 599:
        fields["http.response.status_code"] = status
    stream_status = attributes.get("dialogue.stream_status")
    if type(stream_status) is int and 400 <= stream_status <= 599:
        fields["dialogue.stream_status"] = stream_status
    return fields


def outcome_for(span: ReadableSpan, attributes: Mapping[str, object]) -> str:
    if span.name == HTTP_OPERATION:
        if span.status.status_code is StatusCode.ERROR:
            return "server_error"
        status = attributes.get(
            "dialogue.stream_status", attributes.get("http.response.status_code")
        )
        return (
            "client_error" if isinstance(status, int) and status >= 400 else "success"
        )
    return "error" if span.status.status_code is StatusCode.ERROR else "success"


class RedactedTraceExporter(SpanExporter):
    def __init__(self, metrics: OperationalMetrics | None = None) -> None:
        self.metrics = metrics

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        for span in spans:
            if span.name not in TRACE_OPERATIONS or span.context is None:
                continue
            if span.start_time is None or span.end_time is None:
                continue
            raw_attributes = span.attributes or {}
            attributes = safe_trace_attributes(raw_attributes)
            outcome = outcome_for(span, attributes)
            if self.metrics is not None:
                self.metrics.observe(
                    span.name,
                    {
                        **attributes,
                        "http.response.status_code": attributes.get(
                            "dialogue.stream_status",
                            attributes.get("http.response.status_code"),
                        ),
                        "dialogue.route": raw_attributes.get("dialogue.route"),
                        "dialogue.result": raw_attributes.get("dialogue.result"),
                    },
                    outcome,
                )
            entry = {
                "operation": span.name,
                "trace_id": f"{span.context.trace_id:032x}",
                "span_id": f"{span.context.span_id:016x}",
                "parent_span_id": f"{span.parent.span_id:016x}"
                if span.parent
                else None,
                "started_at_unix_ns": span.start_time,
                "ended_at_unix_ns": span.end_time,
                "duration_ms": round((span.end_time - span.start_time) / 1_000_000, 3),
                "outcome": outcome,
                "attributes": attributes,
            }
            logger.info("%s", json.dumps(entry))
        return SpanExportResult.SUCCESS


def create_tracer(metrics: OperationalMetrics | None = None) -> Tracer:
    provider = TracerProvider(
        sampler=ALWAYS_ON,
        resource=Resource({"service.name": "healthassist"}),
        shutdown_on_exit=False,
    )
    provider.add_span_processor(SimpleSpanProcessor(RedactedTraceExporter(metrics)))
    return provider.get_tracer("healthassist")


def observe_dialogue_result(route: str, result: str) -> None:
    span = get_current_span()
    span.set_attributes({"dialogue.route": route, "dialogue.result": result})


def observe_message_stream_error(status: int) -> None:
    span = get_current_span()
    span.set_attribute("dialogue.stream_status", status)
    if status >= 500:
        span.set_status(StatusCode.ERROR)


@contextmanager
def trace_step(tracer: Tracer, operation: str) -> Iterator[None]:
    with tracer.start_as_current_span(
        operation, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield
        except Exception:
            span.set_status(StatusCode.ERROR)
            raise


class TraceMiddleware:
    def __init__(self, app: ASGIApp, tracer: Tracer) -> None:
        self.app = app
        self.tracer = tracer

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        scope.setdefault("state", {})["request_started_at"] = monotonic()
        with self.tracer.start_as_current_span(
            HTTP_OPERATION,
            context=Context(),
            kind=SpanKind.SERVER,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            trace_id = f"{span.get_span_context().trace_id:032x}"
            method = scope["method"]
            span.set_attribute(
                "http.request.method", method if method in HTTP_METHODS else "OTHER"
            )
            started = False

            async def send_traced(message: Message) -> None:
                nonlocal started
                if message["type"] == "http.response.start":
                    started = True
                    status = message["status"]
                    span.set_attribute("http.response.status_code", status)
                    if status >= 500:
                        span.set_status(StatusCode.ERROR)
                    MutableHeaders(scope=message)["X-Trace-ID"] = trace_id
                await send(message)

            try:
                await self.app(scope, receive, send_traced)
            except Exception:
                span.set_status(StatusCode.ERROR)
                if started:
                    raise RuntimeError("Response interrupted") from None
                response = JSONResponse(
                    {"detail": "服务暂不可用"}, status_code=500, headers=NO_STORE
                )
                await response(scope, receive, send_traced)
            finally:
                route = scope.get("route")
                if isinstance(route, Route):
                    span.set_attribute("http.route", route.path_format)
