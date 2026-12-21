import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, NotRequired, TypedDict
from uuid import UUID, uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field

from healthassist.conversation_lookup import (
    StoredCompoundLookup,
    StoredLookup,
    ToolKind,
)
from healthassist.dialogue_checkpoint import (
    INTERRUPT_CHANNEL,
    DialogueResumeError,
    GraphPause,
    capture_pause,
    graph_config,
    restore_pause,
)
from healthassist.navigation import (
    MEDICATION_CONSULTATION,
    USE_QUESTION,
    asks_about_medication_use,
    mentions_special_population,
)
from healthassist.navigation_api import DEMO_FALLBACK

MAX_CLARIFICATIONS = 5
SYMPTOM = re.compile("头痛|头疼|嗓子疼|咽痛|咳嗽")
SYMPTOM_LABELS = {"头疼": "头痛", "嗓子疼": "咽痛"}
DURATION = re.compile(
    r"(?:[0-9]{1,3}|[一二两三四五六七八九十半]{1,4})(?:分钟|小时|天|周|个月)"
)
CONFIRMED_SEVERITY = re.compile("轻微|中等|很疼|明显|剧烈|严重")
DENIED_SEVERITY = re.compile("不(?:算|太)?(?:严重|明显)|不重|没有明显不适")
CLAUSE_BOUNDARY = re.compile(r"[，,。；;！!？?、]+")
TOPIC_SWITCH = (
    "订单",
    "买过",
    "买了",
    "购买",
    "什么是",
    "科普",
    "换个问题",
    "重新咨询",
)
REFUSALS = ("不想说", "不想回答", "不愿回答", "无法回答", "不清楚", "不知道")
NEGATION = ("不是", "并非", "没有", "不到", "没到", "没有出现", "不")
UNCERTAINTY = ("不确定", "说不准", "可能", "也许", "记不清", "不知道")
SlotName = Literal["duration", "severity"]
LookupKind = Literal["knowledge", "orders", "compound"]
QUESTIONS: dict[SlotName, str] = {
    "duration": "这种不适持续多久了？",
    "severity": "你觉得这次不适有多重？",
}
ORDER_REQUEST = re.compile("买过|买了|买的|购买记录|历史购买|查.{0,6}订单")
KNOWLEDGE_REQUEST = re.compile("什么是|科普|查资料|查阅资料|解释|介绍")
TASK_BOUNDARY = re.compile(r"[，,。；;！!？?、]+|以及|同时|并且|并(?=查|看|了解|问)")


class Severity(StrEnum):
    UNKNOWN = "unknown"
    CONFIRMED = "confirmed"
    DENIED = "denied"


class PendingCompound(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    knowledge_topic: str
    order_question: str
    medication_question: bool = False


def classify_lookup(message: str) -> LookupKind | None:
    compact = "".join(message.split())
    knowledge = KNOWLEDGE_REQUEST.search(compact) is not None
    explicit_order = ORDER_REQUEST.search(compact) is not None
    wants_order = explicit_order or ("订单" in compact and not knowledge)
    if wants_order and (
        knowledge or SYMPTOM.search(compact) or USE_QUESTION.search(compact)
    ):
        return "compound"
    if wants_order:
        return "orders"
    if knowledge:
        return "knowledge"
    return None


class DialogueState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symptom: str | None = None
    duration: str | None = None
    severity: Severity = Severity.UNKNOWN
    reported_severity: str | None = None
    clarification_count: int = 0
    stopped: bool = False
    pending_compound: PendingCompound | None = None


def update_slots(previous: DialogueState, message: str) -> DialogueState:
    compact = "".join(message.split())
    if any(cue in compact for cue in TOPIC_SWITCH):
        return DialogueState()
    state = previous
    slot_start = 0
    symptom_mentioned = False
    for symptom in SYMPTOM.finditer(compact):
        label = SYMPTOM_LABELS.get(symptom[0], symptom[0])
        if compact[: symptom.start()].endswith(NEGATION):
            if label == state.symptom:
                state = DialogueState()
        elif label != state.symptom:
            state = DialogueState(symptom=label)
            if symptom_mentioned:
                slot_start = symptom.end()
        symptom_mentioned = True
    if state.symptom is None:
        return state

    duration = state.duration
    severity, reported = state.severity, state.reported_severity
    for clause in CLAUSE_BOUNDARY.split(compact[slot_start:]):
        uncertain = any(cue in clause for cue in UNCERTAINTY)
        for match in DURATION.finditer(clause):
            if clause[: match.start()].endswith(NEGATION) or uncertain:
                if duration == match[0]:
                    duration = None
            else:
                duration = match[0]
        if uncertain:
            if CONFIRMED_SEVERITY.search(clause):
                severity, reported = Severity.UNKNOWN, None
        elif denied := DENIED_SEVERITY.search(clause):
            severity, reported = Severity.DENIED, denied[0]
        elif confirmed := CONFIRMED_SEVERITY.search(clause):
            if not clause[: confirmed.start()].endswith(NEGATION):
                severity, reported = Severity.CONFIRMED, confirmed[0]
    return state.model_copy(
        update={
            "duration": duration,
            "severity": severity,
            "reported_severity": reported,
            "stopped": state.stopped or any(cue in compact for cue in REFUSALS),
        }
    )


class DialogueCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: DialogueState = Field(default_factory=DialogueState)
    missing_slots: list[SlotName] = Field(default_factory=list)
    route: LookupKind | None = None
    lookup: StoredLookup | StoredCompoundLookup | None = None
    medication_question: bool = False
    graph_pause: GraphPause | None = None
    use_profile: bool = False
    medication_consultation: bool = False


@dataclass(frozen=True)
class SingleDispatch:
    kind: ToolKind
    question: str


@dataclass(frozen=True)
class CompoundDispatch:
    knowledge: str
    orders: str


def start_compound(message: str) -> DialogueState | None:
    knowledge: list[str] = []
    public_topics: list[str] = []
    orders: list[str] = []
    symptom_notes: list[str] = []
    for segment in TASK_BOUNDARY.split(message):
        text = segment.strip()
        if not text:
            continue
        kind = classify_lookup(text)
        if kind == "compound":
            if (
                SYMPTOM.search(text)
                or KNOWLEDGE_REQUEST.search(text)
                or not USE_QUESTION.search(text)
            ):
                return None
            kind = "orders"
        if kind == "orders":
            purchase = USE_QUESTION.split(text, maxsplit=1)[0].strip()
            if purchase:
                orders.append(purchase)
        else:
            knowledge.append(text)
            if kind == "knowledge":
                public_topics.append(text)
            else:
                symptom_notes.append(text)
    if not knowledge or not orders:
        return None
    notes = "。".join(symptom_notes)
    demo_state = update_slots(DialogueState(), notes)
    pending = PendingCompound(
        knowledge_topic="。".join(public_topics if demo_state.symptom else knowledge),
        order_question="。".join(orders),
        medication_question=USE_QUESTION.search(message) is not None
        or asks_about_medication_use(message),
    )
    return demo_state.model_copy(update={"pending_compound": pending})


class DialogueTurn(BaseModel):
    checkpoint: DialogueCheckpoint
    message: str
    dispatch: SingleDispatch | CompoundDispatch | None = None

    @property
    def status(
        self,
    ) -> Literal["needs_clarification", "degraded", "medication_consultation"]:
        if self.checkpoint.medication_consultation:
            return "medication_consultation"
        return "needs_clarification" if self.checkpoint.missing_slots else "degraded"


def medication_consultation_turn() -> DialogueTurn:
    return DialogueTurn(
        checkpoint=DialogueCheckpoint(medication_consultation=True),
        message=MEDICATION_CONSULTATION.guidance,
    )


class GraphState(TypedDict):
    dialogue: dict[str, Any]
    message: str
    route: NotRequired[LookupKind | None]
    turn: NotRequired[dict[str, Any]]


def missing_slots(state: DialogueState) -> list[SlotName]:
    slots: list[SlotName] = []
    if state.duration is None:
        slots.append("duration")
    if state.severity is Severity.UNKNOWN:
        slots.append("severity")
    return slots


def collect_slots(state: GraphState) -> dict[str, object]:
    message = state["message"]
    route = classify_lookup(message)
    if route == "compound":
        dialogue = start_compound(message) or DialogueState()
        return {"dialogue": dialogue.model_dump(mode="json"), "route": route}
    if route is not None:
        return {"dialogue": DialogueState().model_dump(mode="json"), "route": route}
    updated = update_slots(DialogueState.model_validate(state["dialogue"]), message)
    return {
        "dialogue": updated.model_dump(mode="json"),
        "route": "compound" if updated.pending_compound else None,
    }


def choose_reply(state: GraphState) -> Literal["clarify", "limit", "route"]:
    if state.get("route") is not None:
        return "route"
    dialogue = DialogueState.model_validate(state["dialogue"])
    if (
        dialogue.symptom is not None
        and not dialogue.stopped
        and dialogue.clarification_count < MAX_CLARIFICATIONS
        and missing_slots(dialogue)
    ):
        return "clarify"
    return "limit"


def graph_reply(turn: DialogueTurn) -> dict[str, object]:
    return {"turn": turn.model_dump(mode="json", exclude_none=True), "message": ""}


def clarify(state: GraphState) -> dict[str, object]:
    return graph_reply(ask_for_slots(DialogueState.model_validate(state["dialogue"])))


def ask_for_slots(dialogue: DialogueState) -> DialogueTurn:
    missing = missing_slots(dialogue)
    updated = dialogue.model_copy(
        update={"clarification_count": dialogue.clarification_count + 1}
    )
    return DialogueTurn(
        checkpoint=DialogueCheckpoint(
            state=updated,
            missing_slots=missing,
            route="compound" if updated.pending_compound else None,
        ),
        message="".join(QUESTIONS[slot] for slot in missing),
    )


def limit_reply(state: GraphState) -> dict[str, object]:
    dialogue = DialogueState.model_validate(state["dialogue"])
    prefix = f"你描述的持续时间为{dialogue.duration}。" if dialogue.duration else ""
    return graph_reply(
        DialogueTurn(
            checkpoint=DialogueCheckpoint(state=dialogue),
            message=prefix + DEMO_FALLBACK,
        )
    )


def route_reply(state: GraphState) -> dict[str, object]:
    route = state.get("route")
    if route in ("knowledge", "orders"):
        return graph_reply(
            DialogueTurn(
                checkpoint=DialogueCheckpoint(route=route),
                message="已处理本轮资料查询。"
                if route == "knowledge"
                else "已处理本轮订单查询。",
                dispatch=SingleDispatch(route, state["message"]),
            )
        )
    dialogue = DialogueState.model_validate(state["dialogue"])
    pending = dialogue.pending_compound
    if (
        pending is not None
        and pending.medication_question
        and mentions_special_population(state["message"])
    ):
        return graph_reply(medication_consultation_turn())
    return graph_reply(compound_reply(dialogue))


def compound_reply(dialogue: DialogueState) -> DialogueTurn:
    pending = dialogue.pending_compound
    if pending is None:
        return DialogueTurn(
            checkpoint=DialogueCheckpoint(route="compound"),
            message="请分别说明想查的健康资料和本人订单。",
        )
    missing = bool(dialogue.symptom and missing_slots(dialogue))
    if (
        not dialogue.stopped
        and missing
        and dialogue.clarification_count < MAX_CLARIFICATIONS
    ):
        return ask_for_slots(dialogue)
    if dialogue.stopped or missing:
        return DialogueTurn(
            checkpoint=DialogueCheckpoint(
                route="compound",
                state=dialogue.model_copy(update={"pending_compound": None}),
            ),
            message="现有症状信息不足，暂时无法继续复合查询。",
        )

    knowledge = [pending.knowledge_topic] if pending.knowledge_topic else []
    if dialogue.symptom:
        knowledge.extend(
            (
                dialogue.symptom,
                f"持续时间{dialogue.duration}",
                f"自述程度{dialogue.reported_severity}",
            )
        )
    return DialogueTurn(
        checkpoint=DialogueCheckpoint(
            route="compound", medication_question=pending.medication_question
        ),
        message="已处理本轮资料和本人订单查询。",
        dispatch=CompoundDispatch("。".join(knowledge), pending.order_question),
    )


def should_wait(state: GraphState) -> Literal["wait_for_answer", "finish"]:
    turn = DialogueTurn.model_validate(state.get("turn"))
    return "wait_for_answer" if turn.checkpoint.missing_slots else "finish"


def wait_for_answer(state: GraphState) -> dict[str, object]:
    turn = DialogueTurn.model_validate(state.get("turn"))
    answer = interrupt(
        {"message": turn.message, "missing_slots": turn.checkpoint.missing_slots}
    )
    if not isinstance(answer, str):
        raise DialogueResumeError("Dialogue resume requires a user message")
    return {
        "dialogue": turn.checkpoint.state.model_dump(mode="json"),
        "message": answer,
    }


builder = StateGraph(GraphState)
builder.add_node("collect", collect_slots)
builder.add_node("clarify", clarify)
builder.add_node("limit", limit_reply)
builder.add_node("route", route_reply)
builder.add_node("wait_for_answer", wait_for_answer)
builder.add_edge(START, "collect")
builder.add_conditional_edges("collect", choose_reply)
builder.add_edge("clarify", "wait_for_answer")
builder.add_edge("limit", END)
builder.add_conditional_edges(
    "route", should_wait, {"wait_for_answer": "wait_for_answer", "finish": END}
)
builder.add_edge("wait_for_answer", "collect")


def run_dialogue(
    previous: DialogueState,
    message: str,
    *,
    thread_id: UUID | None = None,
    resume: GraphPause | None = None,
) -> DialogueTurn:
    graph_thread = thread_id or (resume.thread_id if resume is not None else uuid4())
    saver = InMemorySaver()
    graph = builder.compile(checkpointer=saver)
    payload: GraphState | Command
    if resume is None:
        payload = {"dialogue": previous.model_dump(mode="json"), "message": message}
    else:
        restore_pause(saver, graph_thread, resume)
        payload = Command(resume={resume.interrupt_id: message})
    result = graph.invoke(payload, config=graph_config(graph_thread))
    turn = DialogueTurn.model_validate(result["turn"])
    if result.get(INTERRUPT_CHANNEL):
        turn.checkpoint.graph_pause = capture_pause(saver, graph_thread)
    elif turn.checkpoint.missing_slots:
        raise DialogueResumeError("Clarification graph did not pause")
    return turn
