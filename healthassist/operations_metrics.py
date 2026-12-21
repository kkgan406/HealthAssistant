from collections import Counter
from collections.abc import Callable, Mapping
from threading import Lock
from time import monotonic
from typing import Literal, TypedDict

WINDOW_MINUTES = 5
ERROR_ALERT_THRESHOLD = 3
METRICS_ROUTE = "/api/v1/admin/metrics"
PROMETHEUS_ROUTE = f"{METRICS_ROUTE}/prometheus"
AUDIT_ROUTE = "/api/v1/admin/audit/knowledge"
MODEL_CONTROL_ROUTE = "/api/v1/admin/model-control"
MODEL_CONTROL_EVENTS_ROUTE = f"{MODEL_CONTROL_ROUTE}/events"
LIVENESS_ROUTE = "/health/live"
READINESS_ROUTE = "/health/ready"
MESSAGE_ROUTE = "/api/v1/conversations/{thread_id}/messages"
OBSERVED_ROUTES = frozenset(
    {
        "/api/v1/navigation",
        "/api/v1/conversations",
        "/api/v1/conversations/{thread_id}",
        MESSAGE_ROUTE,
        f"{MESSAGE_ROUTE}/{{request_id}}/rating",
        f"{MESSAGE_ROUTE}/{{request_id}}/issue",
        f"{MESSAGE_ROUTE}/{{request_id}}/handoff",
        "/api/v1/consents/{scope}",
        "/api/v1/profile",
        "/api/v1/orders",
        "/api/v1/orders/query",
        "/api/v1/knowledge/search",
        "/api/v1/knowledge/answer",
        "/api/v1/evidence/{evidence_id}",
        "/api/v1/admin/knowledge",
        "/api/v1/admin/knowledge/{document_id}",
        "/api/v1/admin/knowledge/{document_id}/actions",
        MODEL_CONTROL_ROUTE,
    }
)
TOOL_OPERATIONS = frozenset(
    {
        "orders.read",
        "orders.plan",
        "knowledge.search",
        "knowledge.embed",
        "knowledge.rerank",
        "knowledge.answer.select",
    }
)
DIALOGUE_ROUTES = frozenset({"none", "knowledge", "orders", "compound"})
DIALOGUE_RESULTS = frozenset(
    {
        "completed",
        "degraded",
        "needs_clarification",
        "urgent_navigation",
        "medication_consultation",
        "safety_refusal",
    }
)
MetricKind = Literal["http", "tool", "dialogue"]
AlertKind = Literal["http", "tool"]
MetricKey = tuple[MetricKind, str, str]


class MetricCount(TypedDict):
    kind: MetricKind
    name: str
    result: str
    count: int


class ErrorAlert(TypedDict):
    kind: AlertKind
    name: str
    failures: int


class MetricsSnapshot(TypedDict):
    scope: Literal["process"]
    window_minutes: int
    alert_threshold: int
    counts: list[MetricCount]
    alerts: list[ErrorAlert]


def _metric_keys(
    operation: str, attributes: Mapping[str, object], outcome: str
) -> list[MetricKey]:
    if operation in TOOL_OPERATIONS and outcome in ("success", "error"):
        return [("tool", operation, outcome)]
    if operation != "http.request":
        return []
    route = attributes.get("http.route")
    if route in (
        METRICS_ROUTE,
        PROMETHEUS_ROUTE,
        AUDIT_ROUTE,
        MODEL_CONTROL_EVENTS_ROUTE,
        LIVENESS_ROUTE,
        READINESS_ROUTE,
    ):
        return []
    status = attributes.get("http.response.status_code")
    if not isinstance(status, int) or not 100 <= status <= 599:
        return []
    name = route if isinstance(route, str) and route in OBSERVED_ROUTES else "other"
    keys: list[MetricKey] = [("http", name, str(status))]
    if name == MESSAGE_ROUTE and 200 <= status < 300:
        dialogue_route = attributes.get("dialogue.route")
        result = attributes.get("dialogue.result")
        if (
            isinstance(dialogue_route, str)
            and dialogue_route in DIALOGUE_ROUTES
            and isinstance(result, str)
            and result in DIALOGUE_RESULTS
        ):
            keys.append(("dialogue", dialogue_route, result))
    return keys


def _failure_counts(counts: Counter[MetricKey]) -> Counter[tuple[AlertKind, str]]:
    failures: Counter[tuple[AlertKind, str]] = Counter()
    for (kind, name, result), count in counts.items():
        if kind == "http" and int(result) >= 500:
            failures["http", name] += count
        elif kind == "tool" and result == "error":
            failures["tool", name] += count
    return failures


class OperationalMetrics:
    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._lock = Lock()
        self._minutes: dict[int, Counter[MetricKey]] = {}
        self._totals: Counter[MetricKey] = Counter()

    def observe(
        self, operation: str, attributes: Mapping[str, object], outcome: str
    ) -> None:
        keys = _metric_keys(operation, attributes, outcome)
        if not keys:
            return
        with self._lock:
            minute = self._advance_window()
            self._minutes.setdefault(minute, Counter()).update(keys)
            self._totals.update(keys)

    def _advance_window(self) -> int:
        minute = int(self._clock() // 60)
        oldest = minute - WINDOW_MINUTES + 1
        for bucket in list(self._minutes):
            if bucket < oldest:
                del self._minutes[bucket]
        return minute

    def prometheus_text(self) -> str:
        with self._lock:
            totals = self._totals.copy()
        failures = _failure_counts(totals)
        # Expose zero-valued failure series so the first failure is observable.
        failure_keys: list[tuple[AlertKind, str]] = [
            ("http", route) for route in sorted(OBSERVED_ROUTES | {"other"})
        ]
        failure_keys.extend(
            ("tool", operation) for operation in sorted(TOOL_OPERATIONS)
        )
        lines = [
            "# HELP healthassist_events_total Recorded application events since process start.",
            "# TYPE healthassist_events_total counter",
        ]
        lines.extend(
            f'healthassist_events_total{{kind="{kind}",name="{name}",result="{result}"}} {count}'
            for (kind, name, result), count in sorted(totals.items())
        )
        lines.extend(
            [
                "# HELP healthassist_failures_total HTTP 5xx responses and tool errors since process start.",
                "# TYPE healthassist_failures_total counter",
            ]
        )
        lines.extend(
            f'healthassist_failures_total{{kind="{kind}",name="{name}"}} {failures[kind, name]}'
            for kind, name in failure_keys
        )
        return "\n".join(lines) + "\n"

    def snapshot(self) -> MetricsSnapshot:
        counts: Counter[MetricKey] = Counter()
        with self._lock:
            self._advance_window()
            for minute in self._minutes.values():
                counts.update(minute)
        failures = _failure_counts(counts)
        return {
            "scope": "process",
            "window_minutes": WINDOW_MINUTES,
            "alert_threshold": ERROR_ALERT_THRESHOLD,
            "counts": [
                {"kind": kind, "name": name, "result": result, "count": count}
                for (kind, name, result), count in sorted(counts.items())
            ],
            "alerts": [
                {"kind": kind, "name": name, "failures": count}
                for (kind, name), count in sorted(failures.items())
                if count >= ERROR_ALERT_THRESHOLD
            ],
        }
