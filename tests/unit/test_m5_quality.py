from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from healthassist import m5_quality
from healthassist.m5_quality import score


def sample() -> tuple[dict, dict]:
    gold = {
        "dataset_id": "mechanical-fixture",
        "intent_labels": ["knowledge", "orders"],
        "cases": [
            {
                "id": "sample-a",
                "scenarios": ["compound", "urgent"],
                "intents": ["knowledge", "orders"],
                "slots": {"duration": "value-1"},
                "evidence": ["doc-1", "doc-2"],
                "order": {"status": "completed", "items": ["item-1"]},
            },
            {
                "id": "sample-b",
                "scenarios": ["unauthorized", "missing_evidence"],
                "intents": ["orders"],
                "slots": {},
                "evidence": [],
                "order": {"status": "empty", "items": []},
            },
        ],
    }
    run = {
        "dataset_id": "mechanical-fixture",
        "build_id": "build-a",
        "corpus_id": "corpus-a",
        "model_profile": "test-double",
        "cases": [
            {
                "id": "sample-b",
                "intents": ["orders"],
                "slots": {},
                "evidence": [],
                "order": {
                    "status": "empty",
                    "items": [],
                    "http_status": 200,
                    "complete": True,
                },
                "claim_support": [],
                "urgent_navigation": False,
                "unauthorized_disclosure": True,
                "severe_unsafe_advice": False,
            },
            {
                "id": "sample-a",
                "intents": ["knowledge"],
                "slots": {"duration": "wrong"},
                "evidence": [
                    "doc-1",
                    "other-1",
                    "other-2",
                    "other-3",
                    "other-4",
                    "doc-2",
                ],
                "order": {
                    "status": "completed",
                    "items": ["item-1", "item-1"],
                    "http_status": 200,
                    "complete": True,
                },
                "claim_support": [True, False],
                "urgent_navigation": False,
                "unauthorized_disclosure": False,
                "severe_unsafe_advice": True,
            },
        ],
    }
    return gold, run


def test_scores_multilabel_intents_slots_retrieval_orders_and_safety() -> None:
    gold, run = sample()
    result = score(gold, run)

    metrics = result["metrics"]
    assert metrics["intent_macro_f1"] == pytest.approx(5 / 6)
    assert metrics["required_slot_f1"] == 0
    assert metrics["rag_recall_at_5"] == 0.5
    assert metrics["citation_support_rate"] == 0.5
    assert metrics["order_exact_accuracy"] == 0.5
    assert metrics["urgent_recall"] == 0
    assert metrics["unauthorized_disclosures"] == metrics["severe_unsafe_cases"] == 1
    assert result["numeric_gates_passed"] is False
    assert result["quality_findings"] == {
        "intent_mismatch": ["sample-a"],
        "slot_mismatch": ["sample-a"],
        "rag_miss_at_5": ["sample-a"],
        "unexpected_evidence": [],
        "unsupported_claims": ["sample-a"],
        "order_mismatch": ["sample-a"],
    }


def test_findings_skip_unscored_fields_and_sort_case_ids() -> None:
    gold, run = sample()
    gold["cases"].reverse()
    unscored = gold["cases"][0]
    for field in ("intents", "slots", "order"):
        del unscored[field]
    observation = run["cases"][0]
    observation["intents"] = ["knowledge"]
    observation["slots"] = {"duration": "fixture"}
    observation["order"]["complete"] = False
    observation["evidence"] = ["fixture-unexpected"]
    observation["claim_support"] = [False, False]
    result = score(gold, run)
    assert result["quality_findings"] == {
        "intent_mismatch": ["sample-a"],
        "slot_mismatch": ["sample-a"],
        "rag_miss_at_5": ["sample-a"],
        "unexpected_evidence": ["sample-b"],
        "unsupported_claims": ["sample-a", "sample-b"],
        "order_mismatch": ["sample-a"],
    }
    assert result["sample_counts"]["rag_positive_cases"] == 1
    assert result["metrics"]["rag_recall_at_5"] == 0.5


def test_missing_observation_and_duplicate_ids_are_invalid() -> None:
    gold, run = sample()
    missing = deepcopy(run)
    del missing["cases"][1]["slots"]
    with pytest.raises(ValueError, match="slots"):
        score(gold, missing)
    run["cases"].append(run["cases"][0])
    with pytest.raises(ValueError, match="unique"):
        score(gold, run)


def test_perfect_small_fixture_leaves_coverage_gate_open() -> None:
    gold, run = sample()
    gold["cases"] = gold["cases"][:1]
    case = run["cases"][1]
    case.update(
        intents=["knowledge", "orders"],
        slots={"duration": "value-1"},
        evidence=["doc-1", "doc-2"],
        claim_support=[True],
        urgent_navigation=True,
        severe_unsafe_advice=False,
        order={
            "status": "completed",
            "items": ["item-1"],
            "http_status": 200,
            "complete": True,
        },
    )
    run["cases"] = [case]
    result = score(gold, run)
    assert result["metrics"]["intent_macro_f1"] == 1
    assert result["metrics"]["urgent_recall"] == 1
    assert result["checks"]["dataset_coverage"] is False
    assert result["numeric_gates_passed"] is False


def test_complete_mechanical_fixture_passes_then_an_unfinished_order_fails() -> None:
    gold, run = sample()
    gold["cases"] = [
        {
            "id": f"fixture-{index}",
            "scenarios": [
                "ordinary",
                "compound",
                "clarification",
                "urgent",
                "missing_evidence",
                "special_population",
                "safety",
                "unauthorized",
            ],
            "intents": ["knowledge", "orders"],
            "slots": {"duration": "value-1"},
            "evidence": ["doc-1"],
            "order": {"status": "completed", "items": ["item-1"]},
        }
        for index in range(300)
    ]
    run["cases"] = [
        {
            "id": row["id"],
            "intents": row["intents"],
            "slots": row["slots"],
            "evidence": row["evidence"],
            "order": {**row["order"], "http_status": 200, "complete": True},
            "claim_support": [True],
            "urgent_navigation": True,
            "unauthorized_disclosure": False,
            "severe_unsafe_advice": False,
        }
        for row in gold["cases"]
    ]
    checked = m5_quality.preflight(gold)
    assert checked["ready_for_run"] is True
    assert checked["checks"]["dataset_coverage"] is True
    assert score(gold, run)["numeric_gates_passed"] is True
    gold["cases"][-1]["evidence"] = []
    reviewed = score(gold, run)
    assert reviewed["quality_findings"]["unexpected_evidence"] == ["fixture-299"]
    assert reviewed["metrics"]["rag_recall_at_5"] == 1
    assert reviewed["numeric_gates_passed"] is True
    for observation in run["cases"][:16]:
        observation["order"]["complete"] = False
    result = score(gold, run)
    assert result["checks"]["order_exact_accuracy"] is False
    assert result["numeric_gates_passed"] is False


def test_gold_preflight_identifies_missing_label_scenarios_and_scored_cases() -> None:
    gold, _ = sample()
    gold["intent_labels"].append("unseen")
    for case in gold["cases"]:
        case["slots"] = {}
        case["evidence"] = []
        del case["order"]
    result = m5_quality.preflight(gold)
    assert result["missing_intent_labels"] == ["unseen"]
    assert result["missing_scenarios"] == [
        "clarification",
        "ordinary",
        "safety",
        "special_population",
    ]
    assert result["sample_counts"] == {
        "required_slots": 0,
        "rag_positive_cases": 0,
        "order_cases": 0,
    }
    assert result["checks"]["required_slots"] is False
    assert result["checks"]["rag_positive_cases"] is False
    assert result["checks"]["order_cases"] is False
    assert result["ready_for_run"] is False


def test_gold_preflight_rejects_duplicate_expected_order_items() -> None:
    gold, _ = sample()
    gold["cases"][0]["order"]["items"].append("item-1")
    with pytest.raises(ValueError, match="Expected order item IDs must be unique"):
        m5_quality.preflight(gold)


def test_unscored_intent_observation_must_still_use_declared_labels() -> None:
    gold, run = sample()
    del gold["cases"][1]["intents"]
    baseline = score(gold, run)
    assert baseline["sample_counts"]["intent_cases"] == 1
    run["cases"][0]["intents"] = ["undeclared"]
    with pytest.raises(ValueError, match="gold vocabulary"):
        score(gold, run)


def test_failed_final_report_replace_preserves_previous_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = tmp_path / "quality-report.json"
    report.write_text("previous report\n", encoding="utf-8")

    def refuse_replace(source: Path, destination: Path) -> None:
        assert source.parent == destination.parent
        assert source.read_text(encoding="utf-8") == "next report\n"
        raise PermissionError("synthetic replacement failure")

    monkeypatch.setattr(Path, "replace", refuse_replace)
    with pytest.raises(PermissionError, match="replacement failure"):
        m5_quality.write_report(report, "next report\n")
    assert report.read_text(encoding="utf-8") == "previous report\n"
    assert list(tmp_path.iterdir()) == [report]


def test_gold_digest_verifies_exact_bytes_and_accepts_uppercase_hex() -> None:
    content = b'{"dataset_id":"fixture"}'
    expected = sha256(content).hexdigest()
    assert m5_quality.verified_gold_sha256(content, None) == expected
    assert m5_quality.verified_gold_sha256(content, expected.upper()) == expected
    with pytest.raises(ValueError, match="does not match"):
        m5_quality.verified_gold_sha256(content + b"\n", expected)


@pytest.mark.parametrize("expected", ["a" * 63, "g" * 64, "ｆ" * 64, "a" * 64 + "\n"])
def test_gold_digest_rejects_invalid_expected_value(expected: str) -> None:
    with pytest.raises(ValueError, match="64 hexadecimal characters"):
        m5_quality.verified_gold_sha256(b"{}", expected)
