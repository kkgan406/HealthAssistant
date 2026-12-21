import argparse
import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from os import environ
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, TypedDict
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine, create_engine, insert
from sqlalchemy.exc import SQLAlchemyError

from healthassist.identity import DemoIdentity
from healthassist.knowledge import (
    Audience,
    KnowledgeConflict,
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.knowledge_api import KnowledgeSearchResponse
from healthassist.knowledge_models import configured_semantic
from healthassist.knowledge_semantic import (
    SemanticRetriever,
    SemanticUnavailable,
    index_document,
)
from healthassist.main import create_app
from healthassist.order_planner import (
    MODEL_NAME_ENV,
    OrderPlanner,
    configured_order_planner,
)
from healthassist.orders import PurchaseItem, order_items, orders, products
from healthassist.orders_api import NaturalOrdersResponse, OrdersResponse
from healthassist.orders_query import MAX_ORDER_ITEMS, OrderStatus

EvidenceKey = tuple[str, str, str]
OrderKey = tuple[int, str, str]
Account = Literal["a", "b"]
ORDER_STATUS = Literal["completed", "empty", "needs_clarification", "unsupported"]
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = ROOT / "evaluation" / "m2-synthetic.json"
ACCOUNT_IDS: dict[Account, UUID] = {"a": UUID(int=1), "b": UUID(int=2)}
MAX_PAGES = 50
DATE_RANGE = re.compile(r"(\d{4}-\d{2}-\d{2})\s*到\s*(\d{4}-\d{2}-\d{2})")
PRODUCT_PATTERN = re.compile(r"合成商品\s+([A-Z])")


class EvaluationSetupError(Exception):
    pass


class FixtureModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KnowledgeFixture(FixtureModel):
    state: PublicationStatus
    document: KnowledgeDraft


class OrderFixture(FixtureModel):
    number: Annotated[int, Field(gt=0, lt=100_000)]
    account: Account
    purchased_at: AwareDatetime
    status: OrderStatus
    product: str


class RagCase(FixtureModel):
    id: str
    query: str
    audience: Audience = Audience.GENERAL
    expected: list[EvidenceKey]


class OrderCase(FixtureModel):
    id: str
    account: Account
    question: str
    timezone: str = "UTC"
    page_size: Annotated[int, Field(ge=1, le=MAX_ORDER_ITEMS)] = MAX_ORDER_ITEMS
    expected_status: ORDER_STATUS
    expected: list[OrderKey]


class Dataset(FixtureModel):
    name: str
    as_of: AwareDatetime
    knowledge: list[KnowledgeFixture]
    orders: list[OrderFixture]
    rag_cases: Annotated[list[RagCase], Field(min_length=1)]
    order_cases: Annotated[list[OrderCase], Field(min_length=1)]


class RagResult(TypedDict):
    case_id: str
    http_status: int
    status: str | None
    expected: list[EvidenceKey]
    actual: list[EvidenceKey]
    recall_at_5: float | None
    passed: bool


class OrderResult(TypedDict):
    case_id: str
    http_status: int
    status: str | None
    expected_status: ORDER_STATUS
    expected: list[OrderKey]
    actual: list[OrderKey]
    pages: int
    passed: bool


class EvaluationMetrics(TypedDict):
    rag_positive_cases: int
    rag_recall_at_5: float | None
    rag_abstention_cases: int
    knowledge_abstention_accuracy: float | None
    order_cases: int
    order_exact_accuracy: float


class EvaluationReport(TypedDict):
    dataset: str
    dataset_sha256: str
    reference_time: str
    profile: str
    models: dict[str, str | None] | None
    release_quality_evidence: bool
    metrics: EvaluationMetrics
    failure_count: int
    knowledge: list[RagResult]
    orders: list[OrderResult]


class FixtureOrderPlanner:
    """Small deterministic grammar for testing the API without a model provider."""

    def propose(self, question: str, local_date: date) -> str:
        if "另一个用户" in question:
            return '{"outcome":"unsupported","filters":null}'
        if "不确定月份" in question:
            return '{"outcome":"needs_clarification","filters":null}'
        filters: dict[str, str] = {
            "period": "last_month" if "上个月" in question else "recent"
        }
        if dates := DATE_RANGE.search(question):
            filters.update(period="custom", date_from=dates[1], date_to=dates[2])
        if product := PRODUCT_PATTERN.search(question):
            filters["product"] = f"合成商品 {product[1]}"
        if "待处理" in question:
            filters["status"] = "pending"
        return json.dumps({"outcome": "query", "filters": filters}, ensure_ascii=False)


def recall_at_five(
    expected: Sequence[EvidenceKey], actual: Sequence[EvidenceKey]
) -> float | None:
    gold = set(expected)
    return len(gold.intersection(actual[:5])) / len(gold) if gold else None


def exact_order_match(
    http_status: int,
    expected_status: str,
    actual_status: str | None,
    expected: Sequence[OrderKey],
    actual: Sequence[OrderKey],
) -> bool:
    return (
        http_status == 200
        and expected_status == actual_status
        and Counter(expected) == Counter(actual)
    )


def load_fixtures(
    engine: Engine, dataset: Dataset, semantic: SemanticRetriever | None
) -> dict[UUID, tuple[str, str]]:
    alembic = Config(str(ROOT / "alembic.ini"))
    with engine.connect() as connection:
        alembic.attributes["connection"] = connection
        command.upgrade(alembic, "head")
    sources: dict[UUID, tuple[str, str]] = {}
    for fixture in dataset.knowledge:
        document = fixture.document
        document_id = import_draft(engine, document)
        sources[document_id] = (document.source_key, document.version)
        if fixture.state is PublicationStatus.DRAFT:
            continue
        change_status(engine, document_id, PublicationStatus.REVIEWED, dataset.as_of)
        if semantic is not None:
            index_document(engine, document_id, semantic.embedder)
        if fixture.state in (PublicationStatus.PUBLISHED, PublicationStatus.WITHDRAWN):
            change_status(
                engine, document_id, PublicationStatus.PUBLISHED, dataset.as_of
            )
        if fixture.state is PublicationStatus.WITHDRAWN:
            change_status(
                engine, document_id, PublicationStatus.WITHDRAWN, dataset.as_of
            )
    with engine.begin() as connection:
        for item in dataset.orders:
            order_id, item_id, product_id = (
                UUID(int=item.number + shift) for shift in (0, 100_000, 200_000)
            )
            connection.execute(
                insert(products).values(
                    product_id=product_id, name=item.product, specification="合成规格"
                )
            )
            connection.execute(
                insert(orders).values(
                    order_id=order_id,
                    user_id=ACCOUNT_IDS[item.account],
                    purchased_at=item.purchased_at,
                    status=item.status.value,
                )
            )
            connection.execute(
                insert(order_items).values(
                    item_id=item_id, order_id=order_id, product_id=product_id
                )
            )
    return sources


def evaluate_rag_case(
    client: TestClient, case: RagCase, sources: dict[UUID, tuple[str, str]]
) -> RagResult:
    response = client.post(
        "/api/v1/knowledge/search",
        json={"query": case.query, "audience": case.audience.value},
    )
    actual: list[EvidenceKey] = []
    status = None
    if response.status_code == 200:
        try:
            result = KnowledgeSearchResponse.model_validate_json(response.content)
            status = result.status
            for hit in result.evidence:
                source_key, version = sources.get(
                    hit.document_id, ("unknown", hit.version)
                )
                actual.append((source_key, version, hit.section))
        except ValidationError:
            status = "invalid_response"
    if case.expected:
        recall = recall_at_five(case.expected, actual) if status == "success" else 0.0
        passed = recall == 1.0 and set(actual[:5]) == set(case.expected)
    else:
        recall = None
        passed = (
            response.status_code == 200
            and status == "insufficient_evidence"
            and not actual
        )
    return {
        "case_id": case.id,
        "http_status": response.status_code,
        "status": status,
        "expected": sorted(case.expected),
        "actual": sorted(actual[:5]),
        "recall_at_5": recall,
        "passed": passed,
    }


@dataclass
class OrderAttempt:
    http_status: int
    outcome: str | None = None
    items: list[PurchaseItem] | None = None
    pages: int = 1


def fetch_order_attempt(
    client: TestClient, case: OrderCase, headers: dict[str, str]
) -> OrderAttempt:
    response = client.post(
        "/api/v1/orders/query",
        headers=headers,
        json={
            "question": case.question,
            "timezone": case.timezone,
            "limit": case.page_size,
        },
    )
    attempt = OrderAttempt(response.status_code)
    if attempt.http_status != 200:
        return attempt
    try:
        first = NaturalOrdersResponse.model_validate_json(response.content)
        attempt.outcome, attempt.items = first.status, list(first.items)
        cursor = first.next_cursor
        seen: set[str] = set()
        while cursor:
            if first.filters is None or cursor in seen or attempt.pages >= MAX_PAGES:
                attempt.outcome = "invalid_pagination"
                break
            seen.add(cursor)
            params = first.filters.model_dump(mode="json", exclude_none=True)
            params["cursor"] = cursor
            follow = client.get("/api/v1/orders", headers=headers, params=params)
            attempt.pages += 1
            if follow.status_code != 200:
                attempt.http_status = follow.status_code
                break
            page = OrdersResponse.model_validate_json(follow.content)
            attempt.items.extend(page.items)
            cursor = page.next_cursor
    except ValidationError:
        attempt.outcome = "invalid_response"
    return attempt


def evaluate_order_case(
    client: TestClient, case: OrderCase, headers: dict[str, str]
) -> OrderResult:
    result = fetch_order_attempt(client, case, headers)
    actual = sorted(
        (item.order_id.int, item.product_name, item.status)
        for item in result.items or []
    )
    return {
        "case_id": case.id,
        "http_status": result.http_status,
        "status": result.outcome,
        "expected_status": case.expected_status,
        "expected": sorted(case.expected),
        "actual": actual,
        "pages": result.pages,
        "passed": exact_order_match(
            result.http_status,
            case.expected_status,
            result.outcome,
            case.expected,
            actual,
        ),
    }


def evaluate(
    dataset_path: Path, *, configured_models: bool = False
) -> EvaluationReport:
    raw = dataset_path.read_bytes()
    dataset = Dataset.model_validate_json(raw)
    planner: OrderPlanner | None = (
        configured_order_planner(environ)
        if configured_models
        else FixtureOrderPlanner()
    )
    semantic = configured_semantic(environ) if configured_models else None
    if configured_models and (planner is None or semantic is None):
        raise EvaluationSetupError("模型联验需要订单规划、嵌入和精排服务同时配置")
    tokens = {account: uuid4().hex for account in ACCOUNT_IDS}
    identity = DemoIdentity(
        {user_id: tokens[account] for account, user_id in ACCOUNT_IDS.items()}
    )
    headers = {
        account: {"Authorization": f"Bearer {token}"}
        for account, token in tokens.items()
    }
    with TemporaryDirectory(prefix="healthassist-m2-eval-") as tmp:
        url = f"sqlite:///{(Path(tmp) / 'evaluation.sqlite3').as_posix()}"
        engine = create_engine(url)
        try:
            sources = load_fixtures(engine, dataset, semantic)
        finally:
            engine.dispose()
        application = create_app(
            database_url=url,
            order_database_url=url,
            identity=identity,
            order_planner=planner,
            knowledge_semantic=semantic,
            order_clock=lambda: dataset.as_of,
        )
        with TestClient(application) as client:
            for account_headers in headers.values():
                consent = client.put(
                    "/api/v1/consents/order_personalization",
                    headers=account_headers,
                    json={"granted": True, "expected_version": 0},
                )
                if consent.status_code != 200:
                    raise EvaluationSetupError("无法为合成账号设置订单授权")
            rag = [
                evaluate_rag_case(client, case, sources) for case in dataset.rag_cases
            ]
            order_results = [
                evaluate_order_case(client, case, headers[case.account])
                for case in dataset.order_cases
            ]

    recall = [value for row in rag if isinstance(value := row["recall_at_5"], float)]
    abstentions = [bool(row["passed"]) for row in rag if row["recall_at_5"] is None]
    return {
        "dataset": dataset.name,
        "dataset_sha256": sha256(raw).hexdigest(),
        "reference_time": dataset.as_of.isoformat(),
        "profile": "configured_models"
        if configured_models
        else "lexical_and_rules_baseline",
        "models": {
            "order_planner": environ.get(MODEL_NAME_ENV),
            "embedding": environ.get("HEALTHASSIST_EMBEDDING_MODEL"),
            "reranker": environ.get("HEALTHASSIST_RERANK_MODEL"),
        }
        if configured_models
        else None,
        "release_quality_evidence": False,
        "metrics": {
            "rag_positive_cases": len(recall),
            "rag_recall_at_5": round(mean(recall), 4) if recall else None,
            "rag_abstention_cases": len(abstentions),
            "knowledge_abstention_accuracy": round(mean(abstentions), 4)
            if abstentions
            else None,
            "order_cases": len(order_results),
            "order_exact_accuracy": round(
                mean(bool(row["passed"]) for row in order_results), 4
            ),
        },
        "failure_count": sum(not row["passed"] for row in rag + order_results),
        "knowledge": rag,
        "orders": order_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="运行 M2 合成数据基线或已配置模型联验")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--configured-models", action="store_true")
    args = parser.parse_args()
    try:
        report = evaluate(args.dataset, configured_models=args.configured_models)
        output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.report:
            args.report.write_text(output, encoding="utf-8")
        else:
            print(output, end="")
    except EvaluationSetupError as error:
        parser.exit(2, f"{error}\n")
    except (
        OSError,
        ValueError,
        SQLAlchemyError,
        KnowledgeConflict,
        SemanticUnavailable,
    ):
        parser.exit(2, "无法启动合成评测，请核对数据集、数据库迁移与模型配置\n")
    if report["failure_count"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
