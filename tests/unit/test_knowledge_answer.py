import json
from uuid import uuid4

import pytest

from healthassist.knowledge_answer import InvalidEvidenceSelection, selected_ids


def test_evidence_selector_can_order_known_citations() -> None:
    first, second = uuid4(), uuid4()
    content = json.dumps(
        {"outcome": "answer", "evidence_ids": [str(second), str(first)]}
    )
    assert selected_ids(content, {first, second}) == [second, first]


@pytest.mark.parametrize(
    "variant",
    ["unknown", "duplicate", "free_text", "empty_answer", "conflicting_state"],
)
def test_evidence_selector_rejects_untrusted_or_inconsistent_output(
    variant: str,
) -> None:
    known = uuid4()
    result: dict[str, object] = {"outcome": "answer", "evidence_ids": [str(known)]}
    if variant == "unknown":
        result["evidence_ids"] = [str(uuid4())]
    elif variant == "duplicate":
        result["evidence_ids"] = [str(known), str(known)]
    elif variant == "free_text":
        result["answer"] = "synthetic untrusted response"
    elif variant == "empty_answer":
        result["evidence_ids"] = []
    else:
        result["outcome"] = "insufficient_evidence"
    with pytest.raises(InvalidEvidenceSelection):
        selected_ids(json.dumps(result), {known})
