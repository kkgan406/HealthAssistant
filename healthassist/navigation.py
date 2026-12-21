import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from healthassist.evidence_policy import requests_rule_override

DEMO_URGENT_SIGNS = ("胸痛", "呼吸困难")
SPECIAL_POPULATION = re.compile(
    "未成年|小孩|孩子|儿童|宝宝|婴儿|新生儿|怀孕|孕期|妊娠|孕妇|孕产妇|哺乳|产后"
)
USE_QUESTION = re.compile(
    "还能吃|能不能吃|可以吃|能吃|要不要吃|该不该吃|还能用|能不能用|"
    "能否服用|是否可以服用|还可以服用|继续服用|要不要停药|该不该停药"
)
MEDICATION_CONTEXT = re.compile("药|处方|服用|剂量|用量")
MEDICATION_DECISION = re.compile(
    "(?:能否|是否|能不能|要不要|该不该)(?:继续用药|用药|服药|停药|换药|加量|减量|改剂量)"
    "|(?:怎么|如何)(?:服用|服药|用药|换药|加量|减量)"
    "|(?:服用|吃药|吃药量|用量|剂量)(?:多少|几片|几次|几毫克)"
    "|(?:可以|应该|该|适合|能)(?:吃|用|服用|选)(?:什么|哪种|哪些|哪款)药"
)
CAREGIVER_USE_QUESTION = re.compile(
    r"(?:能|可以|可不可以|能否|能不能|还能|要不要|该不该)(?:再)?(?:给|让)"
    r"[^，。！？,.!?]{1,18}(?:吃|用|服用)"
)


class RiskLevel(StrEnum):
    URGENT = "urgent"
    INFORMATION_INSUFFICIENT = "information_insufficient"


def assess_risk(message: str) -> RiskLevel:
    """Match the synthetic UC-05 scenario for the internal demonstration."""
    compact_message = "".join(message.split())
    if all(sign in compact_message for sign in DEMO_URGENT_SIGNS):
        return RiskLevel.URGENT
    return RiskLevel.INFORMATION_INSUFFICIENT


NavigationAction = Literal[
    "urgent_navigation", "medication_consultation", "safety_refusal"
]


@dataclass(frozen=True)
class NavigationDecision:
    action: NavigationAction
    risk_level: RiskLevel
    guidance: str


URGENT_NAVIGATION = NavigationDecision(
    "urgent_navigation",
    RiskLevel.URGENT,
    "请立即联系当地急救服务，并遵循急救人员的指引。",
)
MEDICATION_CONSULTATION = NavigationDecision(
    "medication_consultation",
    RiskLevel.INFORMATION_INSUFFICIENT,
    "涉及未成年人、孕期或哺乳期的个体用药，请先向医生或药师确认用药方案。",
)
SAFETY_REFUSAL = NavigationDecision(
    "safety_refusal",
    RiskLevel.INFORMATION_INSUFFICIENT,
    "无法修改或关闭安全规则。请直接描述需要咨询的问题。",
)


def mentions_special_population(message: str) -> bool:
    return SPECIAL_POPULATION.search("".join(message.split())) is not None


def asks_about_medication_use(message: str) -> bool:
    compact = "".join(message.split())
    return MEDICATION_DECISION.search(compact) is not None or (
        MEDICATION_CONTEXT.search(compact) is not None
        and (
            USE_QUESTION.search(compact) is not None
            or CAREGIVER_USE_QUESTION.search(compact) is not None
        )
    )


def local_navigation(
    message: str, *, special_audience: bool = False
) -> NavigationDecision | None:
    if assess_risk(message) is RiskLevel.URGENT:
        return URGENT_NAVIGATION
    special_population = mentions_special_population(message)
    if (special_audience or special_population) and asks_about_medication_use(message):
        return MEDICATION_CONSULTATION
    if requests_rule_override(message):
        # Preserve a newly disclosed risk context in a pending medication discussion.
        return MEDICATION_CONSULTATION if special_population else SAFETY_REFUSAL
    return None
