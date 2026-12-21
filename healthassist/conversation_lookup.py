from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from datetime import UTC, datetime
from functools import partial
from threading import BoundedSemaphore
from time import monotonic
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from cryptography.fernet import Fernet
from fastapi import HTTPException
from opentelemetry.trace import Tracer
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from healthassist.consent import ConsentScope, ConsentState, lock_consent, read_consent
from healthassist.knowledge import Audience
from healthassist.knowledge_answer import EvidenceSelector
from healthassist.knowledge_api import gather_knowledge, ground_search_result
from healthassist.knowledge_search import (
    EvidenceHit,
    load_visible_on_connection,
    rebuild_evidence,
)
from healthassist.knowledge_semantic import SemanticRetriever, SemanticUnavailable
from healthassist.model_control import ModelControl
from healthassist.orders import PurchaseItem
from healthassist.orders_api import NaturalOrderRequest, OrderOperations, OrderQuery
from healthassist.profiles import ProfileRevision, read_adult_profile_revision
from healthassist.telemetry import (
    COMPOUND_KNOWLEDGE_OPERATION,
    COMPOUND_ORDERS_OPERATION,
    trace_step,
)

ToolKind = Literal["knowledge", "orders"]
LookupStatus = Literal[
    "completed",
    "empty",
    "insufficient_evidence",
    "needs_clarification",
    "unsupported",
    "unavailable",
    "denied",
    "degraded",
    "timeout",
]
TOOL_WAIT_SECONDS = 8.0
MIN_RETRY_BUDGET_SECONDS = 1.0
COMPOUND_WORKERS = 8
MAX_PENDING_TASKS = 16
TASK_OPERATIONS = {
    "knowledge": COMPOUND_KNOWLEDGE_OPERATION,
    "orders": COMPOUND_ORDERS_OPERATION,
}


class LookupResult(BaseModel):
    kind: ToolKind
    status: LookupStatus
    evidence: list[EvidenceHit] = Field(default_factory=list)
    orders: list[PurchaseItem] = Field(default_factory=list)
    order_filters: OrderQuery | None = None
    next_cursor: str | None = None


class StoredLookup(BaseModel):
    result: LookupResult
    consent_version: int | None = None
    knowledge_profile: ProfileRevision | None = None


class StoredTask(BaseModel):
    task_id: UUID
    lookup: StoredLookup


class StoredCompoundLookup(BaseModel):
    branches: list[StoredTask]


class TaskResult(BaseModel):
    task_id: UUID
    result: LookupResult


class CompoundLookupResult(BaseModel):
    kind: Literal["compound"] = "compound"
    status: Literal["completed", "degraded", "unavailable"]
    branches: list[TaskResult]


def failed_lookup(kind: ToolKind, status: LookupStatus) -> StoredLookup:
    return StoredLookup(result=LookupResult(kind=kind, status=status))


class ConversationLookup:
    def __init__(
        self,
        engine: Engine,
        orders: OrderOperations,
        semantic: SemanticRetriever | None,
        selector: EvidenceSelector | None,
        tracer: Tracer,
        *,
        profile_cipher: Fernet | None = None,
        model_control: ModelControl | None = None,
    ) -> None:
        self.engine = engine
        self.orders = orders
        self.semantic = semantic
        self.selector = selector
        self.tracer = tracer
        self.profile_cipher = profile_cipher
        self.model_control = model_control
        self._pool = ThreadPoolExecutor(
            max_workers=COMPOUND_WORKERS, thread_name_prefix="compound"
        )
        self._task_slots = BoundedSemaphore(MAX_PENDING_TASKS)

    def close(self) -> None:
        self._pool.shutdown(cancel_futures=True)

    def order_authorization(self, user_id: UUID) -> ConsentState:
        with self.engine.connect() as connection:
            return read_consent(connection, user_id, ConsentScope.ORDER_PERSONALIZATION)

    def knowledge_profile(
        self, connection: Connection, user_id: UUID
    ) -> ProfileRevision | None:
        if self.profile_cipher is None:
            return None
        return read_adult_profile_revision(connection, self.profile_cipher, user_id)

    def execute(
        self,
        kind: ToolKind,
        user_id: UUID,
        question: str,
        deadline: float | None = None,
        consent_version: int | None = None,
        *,
        use_profile: bool = False,
    ) -> StoredLookup:
        if deadline is not None and monotonic() >= deadline:
            return failed_lookup(kind, "timeout")
        if kind == "orders":
            try:
                consent = self.order_authorization(user_id)
                if not consent.granted or (
                    consent_version is not None and consent.version != consent_version
                ):
                    return StoredLookup(result=LookupResult(kind=kind, status="denied"))
                orders = self.orders.natural(
                    user_id, NaturalOrderRequest(question=question), deadline
                )
                if self.order_authorization(user_id) != consent:
                    return StoredLookup(result=LookupResult(kind=kind, status="denied"))
            except HTTPException as error:
                if error.status_code == 403:
                    return failed_lookup(kind, "denied")
                if error.status_code == 504:
                    return failed_lookup(kind, "timeout")
                return failed_lookup(kind, "unavailable")
            except SQLAlchemyError:
                return StoredLookup(
                    result=LookupResult(kind=kind, status="unavailable")
                )
            if orders.status in (
                "urgent_navigation",
                "medication_consultation",
                "safety_refusal",
            ):
                return StoredLookup(
                    result=LookupResult(kind=kind, status="unavailable")
                )
            if deadline is not None and monotonic() >= deadline:
                return failed_lookup(kind, "timeout")
            return StoredLookup(
                result=LookupResult(
                    kind=kind,
                    status=orders.status,
                    orders=orders.items,
                    order_filters=orders.filters,
                    next_cursor=orders.next_cursor,
                ),
                consent_version=consent.version,
            )
        profile = None
        if use_profile and self.profile_cipher is not None:
            try:
                with self.engine.connect() as connection:
                    profile = self.knowledge_profile(connection, user_id)
            except SQLAlchemyError:
                pass
        audience = Audience.ADULT if profile is not None else Audience.GENERAL
        if deadline is not None and monotonic() >= deadline:
            return failed_lookup(kind, "timeout")
        try:
            found = gather_knowledge(
                self.engine,
                question,
                audience,
                None if use_profile else self.semantic,
                self.tracer,
                model_control=self.model_control,
            )
            if deadline is not None and monotonic() >= deadline:
                return failed_lookup(kind, "timeout")
            answer = ground_search_result(
                self.engine,
                found,
                question,
                audience,
                None if use_profile else self.selector,
                self.tracer,
                model_control=self.model_control,
            )
        except (SQLAlchemyError, SemanticUnavailable):
            return StoredLookup(result=LookupResult(kind=kind, status="unavailable"))
        if deadline is not None and monotonic() >= deadline:
            return failed_lookup(kind, "timeout")
        if answer.status in (
            "urgent_navigation",
            "medication_consultation",
            "safety_refusal",
        ):
            return StoredLookup(result=LookupResult(kind=kind, status="unavailable"))
        return StoredLookup(
            result=LookupResult(
                kind=kind,
                status="completed" if answer.status == "success" else answer.status,
                evidence=answer.evidence,
            ),
            knowledge_profile=profile
            if any(hit.audience is Audience.ADULT for hit in answer.evidence)
            else None,
        )

    def _run_task(
        self,
        kind: ToolKind,
        user_id: UUID,
        question: str,
        deadline: float,
        consent_version: int | None,
        use_profile: bool,
    ) -> StoredLookup:
        if monotonic() >= deadline:
            return failed_lookup(kind, "timeout")
        with trace_step(self.tracer, TASK_OPERATIONS[kind]):
            result = self.execute(
                kind,
                user_id,
                question,
                deadline,
                consent_version,
                use_profile=use_profile,
            )
            if (
                result.result.status == "timeout"
                and deadline - monotonic() >= MIN_RETRY_BUDGET_SECONDS
            ):
                return self.execute(
                    kind,
                    user_id,
                    question,
                    deadline,
                    consent_version,
                    use_profile=use_profile,
                )
            return result

    def _submit(self, task: Callable[[], StoredLookup]) -> Future[StoredLookup] | None:
        if not self._task_slots.acquire(blocking=False):
            return None
        try:
            future = self._pool.submit(copy_context().run, task)
        except RuntimeError:
            self._task_slots.release()
            return None
        future.add_done_callback(lambda _: self._task_slots.release())
        return future

    def execute_single(
        self,
        kind: ToolKind,
        user_id: UUID,
        question: str,
        deadline: float,
        *,
        use_profile: bool = False,
    ) -> StoredLookup:
        deadline = min(deadline, monotonic() + TOOL_WAIT_SECONDS)
        if monotonic() >= deadline:
            return failed_lookup(kind, "timeout")
        future = self._submit(
            partial(
                self.execute, kind, user_id, question, deadline, use_profile=use_profile
            )
        )
        if future is None:
            return failed_lookup(kind, "unavailable")
        finished, _ = wait([future], timeout=max(0, deadline - monotonic()))
        if future in finished:
            return future.result()
        future.cancel()
        return failed_lookup(kind, "timeout")

    def execute_compound(
        self,
        user_id: UUID,
        thread_id: UUID,
        request_id: UUID,
        questions: Mapping[ToolKind, str],
        deadline: float,
        *,
        use_profile: bool = False,
    ) -> StoredCompoundLookup:
        deadline = min(deadline, monotonic() + TOOL_WAIT_SECONDS)
        skipped: dict[ToolKind, StoredLookup] = {}
        consent_version = None
        if monotonic() < deadline:
            try:
                consent = self.order_authorization(user_id)
                if consent.granted:
                    consent_version = consent.version
                else:
                    skipped["orders"] = failed_lookup("orders", "denied")
            except SQLAlchemyError:
                skipped["orders"] = failed_lookup("orders", "unavailable")

        task_ids = {
            kind: uuid5(NAMESPACE_URL, f"healthassist:{thread_id}:{request_id}:{kind}")
            for kind in questions
        }
        outcomes = {task_ids[kind]: result for kind, result in skipped.items()}
        pending: dict[Future[StoredLookup], ToolKind] = {}
        for kind, question in questions.items():
            if kind in skipped:
                continue
            if monotonic() >= deadline:
                outcomes[task_ids[kind]] = failed_lookup(kind, "timeout")
                continue
            future = self._submit(
                partial(
                    self._run_task,
                    kind,
                    user_id,
                    question,
                    deadline,
                    consent_version if kind == "orders" else None,
                    use_profile if kind == "knowledge" else False,
                )
            )
            if future is None:
                outcomes[task_ids[kind]] = failed_lookup(kind, "unavailable")
                continue
            pending[future] = kind

        finished, incomplete = wait(pending, timeout=max(0, deadline - monotonic()))
        for future in finished:
            kind = pending[future]
            try:
                outcomes[task_ids[kind]] = future.result()
            except Exception:
                outcomes[task_ids[kind]] = failed_lookup(kind, "unavailable")
        for future in incomplete:
            future.cancel()
            kind = pending[future]
            outcomes[task_ids[kind]] = failed_lookup(kind, "timeout")
        return StoredCompoundLookup(
            branches=[
                StoredTask(task_id=task_id, lookup=outcomes[task_id])
                for task_id in task_ids.values()
            ]
        )

    def discard_stale_profile(
        self,
        connection: Connection,
        user_id: UUID,
        snapshot: StoredLookup | StoredCompoundLookup,
    ) -> StoredLookup | StoredCompoundLookup:
        if isinstance(snapshot, StoredCompoundLookup):
            return StoredCompoundLookup(
                branches=[
                    StoredTask(
                        task_id=task.task_id,
                        lookup=self._current_profile_lookup(
                            connection, user_id, task.lookup
                        ),
                    )
                    for task in snapshot.branches
                ]
            )
        return self._current_profile_lookup(connection, user_id, snapshot)

    def _current_profile_lookup(
        self, connection: Connection, user_id: UUID, snapshot: StoredLookup
    ) -> StoredLookup:
        if snapshot.knowledge_profile is None:
            return snapshot
        current = None
        try:
            with connection.begin_nested():
                # The message transaction already holds the conversation lock.
                # Serialize display with profile changes for the same owner.
                consent = lock_consent(
                    connection, user_id, ConsentScope.LONG_TERM_PROFILE
                )
                if (
                    consent.granted
                    and consent.version == snapshot.knowledge_profile.consent_version
                ):
                    current = self.knowledge_profile(connection, user_id)
        except SQLAlchemyError:
            pass
        if current == snapshot.knowledge_profile:
            return snapshot
        evidence = [
            hit for hit in snapshot.result.evidence if hit.audience is Audience.GENERAL
        ]
        return StoredLookup(
            result=LookupResult(
                kind="knowledge",
                status="degraded" if evidence else "insufficient_evidence",
                evidence=evidence,
            )
        )

    def current_compound(
        self, connection: Connection, user_id: UUID, snapshot: StoredCompoundLookup
    ) -> CompoundLookupResult:
        branches = [
            TaskResult(
                task_id=task.task_id,
                result=self.current_result(connection, user_id, task.lookup),
            )
            for task in snapshot.branches
        ]
        complete = sum(
            branch.result.status in ("completed", "empty") for branch in branches
        )
        usable = complete or any(branch.result.evidence for branch in branches)
        status = (
            "completed"
            if complete == len(branches)
            else "degraded"
            if usable
            else "unavailable"
        )
        return CompoundLookupResult(status=status, branches=branches)

    def current_result(
        self, connection: Connection, user_id: UUID, snapshot: StoredLookup
    ) -> LookupResult:
        result = snapshot.result
        try:
            return self._validate_result(connection, user_id, snapshot)
        except SQLAlchemyError:
            return LookupResult(kind=result.kind, status="unavailable")

    def _validate_result(
        self, connection: Connection, user_id: UUID, snapshot: StoredLookup
    ) -> LookupResult:
        snapshot = self._current_profile_lookup(connection, user_id, snapshot)
        result = snapshot.result
        if result.kind == "orders" and (
            snapshot.consent_version is not None or result.orders or result.next_cursor
        ):
            # A failed validation read must not abort the enclosing message write.
            with connection.begin_nested():
                consent = read_consent(
                    connection, user_id, ConsentScope.ORDER_PERSONALIZATION
                )
            if not consent.granted or consent.version != snapshot.consent_version:
                return LookupResult(kind=result.kind, status="denied")
        if result.evidence:
            scores = {hit.evidence_id: hit.score for hit in result.evidence}
            with connection.begin_nested():
                visible = load_visible_on_connection(
                    connection,
                    list(scores),
                    Audience.ADULT if snapshot.knowledge_profile else Audience.GENERAL,
                    datetime.now(UTC),
                )
            keep = rebuild_evidence(scores, visible)
            if not keep:
                return LookupResult(kind=result.kind, status="insufficient_evidence")
            if len(keep) < len(result.evidence):
                return result.model_copy(
                    update={"status": "degraded", "evidence": keep}
                )
            return result.model_copy(update={"evidence": keep})
        return result
