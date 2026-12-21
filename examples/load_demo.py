"""Measure HTTP response times against the local synthetic demo."""

import argparse
import asyncio
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import ceil, isfinite
from pathlib import Path
from time import perf_counter
from typing import Literal, TypedDict
from uuid import UUID, uuid4

import httpx
from pydantic import ValidationError

from healthassist.consent_api import ConsentResponse
from healthassist.knowledge_answer import GroundedAnswer
from healthassist.messages_api import MessageResponse
from healthassist.navigation_api import NavigationResponse

Outcome = Literal["success", "degraded", "error"]
P95_LIMITS_MS = {"knowledge": 3000, "compound": 5000, "urgent": 500}
SCENARIOS = tuple(P95_LIMITS_MS)
KNOWLEDGE_TITLE = "合成订单资料"
CONVERSATIONS = "/api/v1/conversations"
CONSENT = "/api/v1/consents/order_personalization"
HARD_BUDGET_MS = 10_000


@dataclass(frozen=True)
class Sample:
    scenario: str
    elapsed_ms: float
    outcome: Outcome
    response_code: str
    degradation_reason: str | None = None


@dataclass(frozen=True)
class LoadSettings:
    workers: int
    seconds: float
    interval: float


class ScenarioReport(TypedDict):
    requests: int
    latency_ms: dict[str, float]
    outcomes: dict[str, int]
    degradation_reasons: dict[str, int]


class P95Check(TypedDict):
    limit_ms: int
    status: Literal["passed", "exceeded", "missing"]


class LoadReport(TypedDict):
    elapsed_seconds: float
    requests: int
    requests_per_second: float
    outcomes: dict[str, int]
    response_codes: dict[str, int]
    requests_by_instance: dict[str, int]
    error_rate: float | None
    degraded_rate: float | None
    over_10s: int
    by_scenario: dict[str, ScenarioReport]
    p95_checks: dict[str, P95Check]
    passed: bool


def summarize(
    samples: list[Sample],
    elapsed_seconds: float,
    *,
    requests_by_instance: dict[str, int] | None = None,
) -> LoadReport:
    grouped: dict[str, list[Sample]] = defaultdict(list)
    for sample in samples:
        grouped[sample.scenario].append(sample)
    by_scenario: dict[str, ScenarioReport] = {}
    p95_checks: dict[str, P95Check] = {
        scenario: {"limit_ms": limit, "status": "missing"}
        for scenario, limit in P95_LIMITS_MS.items()
    }
    for scenario, rows in grouped.items():
        times = sorted(row.elapsed_ms for row in rows)
        percentiles = {
            f"p{percent}": times[ceil(len(times) * percent / 100) - 1]
            for percent in (50, 95, 99)
        }
        check = p95_checks.get(scenario)
        if check is not None:
            check["status"] = (
                "passed" if percentiles["p95"] <= check["limit_ms"] else "exceeded"
            )
        by_scenario[scenario] = {
            "requests": len(rows),
            "latency_ms": {
                name: round(measurement, 3) for name, measurement in percentiles.items()
            },
            "outcomes": dict(Counter(row.outcome for row in rows)),
            "degradation_reasons": dict(
                Counter(
                    row.degradation_reason or "unspecified"
                    for row in rows
                    if row.outcome == "degraded"
                )
            ),
        }
    count = len(samples)
    instance_counts = (
        {"primary": count} if requests_by_instance is None else requests_by_instance
    )
    outcomes = Counter(sample.outcome for sample in samples)
    over_budget = sum(sample.elapsed_ms > HARD_BUDGET_MS for sample in samples)
    return {
        "elapsed_seconds": round(elapsed_seconds, 3),
        "requests": count,
        "requests_per_second": round(count / elapsed_seconds, 3),
        "outcomes": dict(outcomes),
        "response_codes": dict(Counter(sample.response_code for sample in samples)),
        "requests_by_instance": instance_counts,
        "error_rate": outcomes["error"] / count if count else None,
        "degraded_rate": outcomes["degraded"] / count if count else None,
        "over_10s": over_budget,
        "by_scenario": by_scenario,
        "p95_checks": p95_checks,
        "passed": (
            not (outcomes["error"] or outcomes["degraded"] or over_budget)
            and all(check["status"] == "passed" for check in p95_checks.values())
            and all(instance_counts.values())
        ),
    }


def classify(
    response: httpx.Response, scenario: str, product: str
) -> tuple[Outcome, str | None]:
    if response.status_code != 200:
        return "error", None
    try:
        if scenario == "urgent":
            urgent = NavigationResponse.model_validate_json(response.content)
            return (
                "success" if urgent.status == "urgent_navigation" else "error"
            ), None
        if scenario == "knowledge":
            answer = GroundedAnswer.model_validate_json(response.content)
            if answer.status in ("degraded", "unavailable"):
                return "degraded", f"knowledge:{answer.status}"
            if answer.status == "success" and any(
                hit.title == KNOWLEDGE_TITLE for hit in answer.evidence
            ):
                return "success", None
            return "error", None
        message = MessageResponse.model_validate_json(response.content)
    except ValidationError:
        return "error", None

    compound = message.lookup
    if compound is None or compound.kind != "compound":
        return "error", None
    branches = {task.result.kind: task.result for task in compound.branches}
    orders = branches.get("orders")
    knowledge = branches.get("knowledge")
    if not orders or not knowledge or len(compound.branches) != 2:
        return "error", None
    products = [item.product_name for item in orders.orders]
    if products and products != [product]:
        return "error", None
    if compound.status in ("degraded", "unavailable"):
        return "degraded", f"knowledge:{knowledge.status},orders:{orders.status}"
    if (
        orders.status == knowledge.status == "completed"
        and products == [product]
        and any(hit.title == KNOWLEDGE_TITLE for hit in knowledge.evidence)
    ):
        return "success", None
    return "error", None


async def send(
    client: httpx.AsyncClient,
    scenario: str,
    thread: UUID,
    headers: dict[str, str],
    product: str,
) -> Sample:
    start = perf_counter()
    try:
        if scenario == "knowledge":
            response = await client.post(
                "/api/v1/knowledge/answer", json={"query": KNOWLEDGE_TITLE}
            )
        elif scenario == "urgent":
            response = await client.post(
                "/api/v1/navigation", json={"message": "胸痛、呼吸困难"}
            )
        else:
            response = await client.post(
                f"{CONVERSATIONS}/{thread}/messages",
                headers=headers,
                json={
                    "request_id": str(uuid4()),
                    "message": f"什么是{KNOWLEDGE_TITLE}？我最近买过什么？",
                },
            )
    except httpx.RequestError as error:
        return Sample(
            scenario, (perf_counter() - start) * 1000, "error", type(error).__name__
        )
    elapsed_ms = (perf_counter() - start) * 1000
    outcome, reason = classify(response, scenario, product)
    return Sample(
        scenario,
        elapsed_ms,
        outcome,
        f"http_{response.status_code}",
        reason,
    )


async def run_load(
    client: httpx.AsyncClient,
    tokens: dict[str, str],
    settings: LoadSettings,
    *,
    peer: httpx.AsyncClient | None = None,
) -> LoadReport:
    subjects = [
        ({"Authorization": f"Bearer {tokens['user_a']}"}, "合成商品 A"),
        ({"Authorization": f"Bearer {tokens['user_b']}"}, "合成商品 B"),
    ]
    for headers, _ in subjects:
        response = await client.get(CONSENT, headers=headers)
        state = ConsentResponse.model_validate_json(response.raise_for_status().content)
        if not state.granted:
            grant = await client.put(
                CONSENT,
                headers=headers,
                json={"granted": True, "expected_version": state.version},
            )
            grant.raise_for_status()

    sessions = []
    for index in range(settings.workers):
        headers, product = subjects[index % len(subjects)]
        response = await client.post(CONVERSATIONS, headers=headers)
        thread = UUID(response.raise_for_status().json()["thread_id"])
        sessions.append((thread, headers, product))

    targets = [("primary", client)]
    if peer is not None:
        targets.append(("peer", peer))
    instance_counts = dict.fromkeys((name for name, _ in targets), 0)
    samples: list[Sample] = []
    start = perf_counter()
    deadline = start + settings.seconds

    async def worker(
        index: int, thread: UUID, headers: dict[str, str], product: str
    ) -> None:
        turn = 0
        while turn == 0 or perf_counter() < deadline:
            scenario = SCENARIOS[(index + turn) % len(SCENARIOS)]
            name, target = targets[(index + turn) % len(targets)]
            samples.append(await send(target, scenario, thread, headers, product))
            instance_counts[name] += 1
            turn += 1
            remaining = deadline - perf_counter()
            if remaining <= settings.interval:
                break
            await asyncio.sleep(settings.interval)

    async with asyncio.TaskGroup() as workers:
        for index, session in enumerate(sessions):
            workers.create_task(worker(index, *session))
    remaining = deadline - perf_counter()
    if remaining > 0:
        await asyncio.sleep(remaining)
    return summarize(
        samples, perf_counter() - start, requests_by_instance=instance_counts
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokens", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--peer-port", type=int)
    parser.add_argument("--workers", type=int, default=20)
    parser.add_argument("--seconds", type=float, default=900)
    parser.add_argument("--interval", type=float, default=1)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.workers < 1:
        parser.error("--port 或 --workers 超出范围")
    if args.peer_port is not None and (
        not 1 <= args.peer_port <= 65535 or args.peer_port == args.port
    ):
        parser.error("--peer-port 必须是不同于 --port 的有效端口")
    if not isfinite(args.seconds) or args.seconds <= 0:
        parser.error("--seconds 必须为有限正数")
    if not isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval 必须为有限正数")

    async def measure() -> LoadReport:
        tokens = dict(
            entry.split("=", 1)
            for entry in args.tokens.read_text(encoding="utf-8").splitlines()
            if entry
        )

        def connect(port: int) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                timeout=12,
                limits=httpx.Limits(
                    max_connections=args.workers, max_keepalive_connections=args.workers
                ),
                trust_env=False,
            )

        settings = LoadSettings(args.workers, args.seconds, args.interval)
        async with connect(args.port) as client:
            if args.peer_port is not None:
                async with connect(args.peer_port) as peer:
                    return await run_load(client, tokens, settings, peer=peer)
            return await run_load(client, tokens, settings)

    try:
        report = asyncio.run(measure())
    except (OSError, ValueError, KeyError, httpx.HTTPError):
        parser.exit(1, "无法准备压测，请核对演示服务及其令牌文件。\n")
    print(
        json.dumps(
            {
                "workers": args.workers,
                "requested_seconds": args.seconds,
                "interval_seconds": args.interval,
                "cache_hit_rate": None,
                **report,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
