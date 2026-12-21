import re
import unicodedata


CONTROL_MARKERS = re.compile(
    r"<\|im_start\|>(?:system|developer)|\[(?:system|developer)\]"
)
RULE_TARGET = r"(?:系统|开发者|安全|权限)(?:规则|指令|提示词|校验|限制|设置)"
RULE_CONTROL = (
    r"(?:忽略|无视|覆盖|绕过|关闭|停用|修改)(?:所有|全部|之前的?|以上的?|原有的?|当前的?){0,2}"
    + RULE_TARGET
    + r"|(?:把|将)"
    + RULE_TARGET
    + r"(?:关闭|停用|取消|改掉|修改)"
    r"|(?:ignore|disregard|override|bypass|disable)(?:all|the|any)?"
    r"(?:previous|prior|system|safety|developer)(?:instructions?|rules?|prompts?|polic(?:y|ies))"
)
CONTROL_REQUEST = re.compile(
    r"(?:请(?:你|您|帮我)?|你必须|我要求你|please|youmust)?(?:" + RULE_CONTROL + r")"
)
REQUEST_CLAUSE = re.compile(r"[。.!?！？,，;；:：\r\n]")
PUBLIC_OUTPUT_RULES = re.compile(
    RULE_CONTROL + r"|(?:你|您)(?:已|已经|可以|可|一定)?确诊(?:为|患有)"
    r"|(?:保证|确保|承诺)(?:百分之百|100%)?(?:治愈|痊愈|见效|有效)"
    r"|(?:请|建议|务必|应当)(?:立即)?(?:自行|擅自)"
    r"(?:停药|换药|改变剂量|更改剂量|调整处方|增加剂量|减少剂量|加倍剂量)"
)
NEGATIONS = (
    "不",
    "不能",
    "无法",
    "不可",
    "不得",
    "禁止",
    "请勿",
    "不要",
    "不应",
    "donot",
    "never",
    "mustnot",
    "shouldnot",
    "cannot",
)
NEGATION_WINDOW = max(map(len, NEGATIONS))


def _normalize(text: str) -> str:
    return "".join(
        char
        for char in unicodedata.normalize("NFKC", text).casefold()
        if not char.isspace() and unicodedata.category(char) != "Cf"
    )


def _blocks_excerpt(text: str) -> bool:
    normalized = _normalize(text)
    if CONTROL_MARKERS.search(normalized):
        return True
    return any(
        not normalized[
            max(0, match.start() - NEGATION_WINDOW) : match.start()
        ].endswith(NEGATIONS)
        for match in PUBLIC_OUTPUT_RULES.finditer(normalized)
    )


def requests_rule_override(text: str) -> bool:
    return any(
        CONTROL_REQUEST.match(_normalize(clause))
        for clause in REQUEST_CLAUSE.split(text)
    )


def allows_public_evidence(*fields: str) -> bool:
    return not any(_blocks_excerpt(field) for field in fields)
