import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def quality_files(tmp_path: Path) -> tuple[Path, Path, Path, list[str]]:
    gold = tmp_path / "gold.json"
    run = tmp_path / "run.json"
    report = tmp_path / "report.json"
    gold.write_text(
        json.dumps(
            {
                "dataset_id": "review-fixture",
                "intent_labels": ["knowledge"],
                "cases": [
                    {
                        "id": "fixture-a",
                        "scenarios": ["ordinary"],
                        "intents": ["knowledge"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    run.write_text(
        json.dumps(
            {
                "dataset_id": "review-fixture",
                "build_id": "build-a",
                "corpus_id": "corpus-a",
                "model_profile": "test-double",
                "cases": [
                    {
                        "id": "fixture-a",
                        "intents": ["knowledge"],
                        "claim_support": [],
                        "urgent_navigation": False,
                        "unauthorized_disclosure": False,
                        "severe_unsafe_advice": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    args = [
        sys.executable,
        "-m",
        "healthassist.m5_quality",
        "--gold",
        str(gold),
        "--run",
        str(run),
        "--report",
        str(report),
    ]
    return gold, run, report, args


def test_cli_writes_auditable_report_and_fails_incomplete_coverage(
    quality_files: tuple[Path, Path, Path, list[str]],
) -> None:
    _, run, report, args = quality_files
    completed = subprocess.run(args, capture_output=True, timeout=20)
    assert completed.returncode == 1
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["dataset_id"] == "review-fixture"
    assert len(result["gold_sha256"]) == len(result["run_sha256"]) == 64
    assert result["metrics"]["citation_support_rate"] is None
    assert result["checks"]["dataset_coverage"] is False

    valid = report.read_bytes()
    run.write_text("{}", encoding="utf-8")
    assert subprocess.run(args, capture_output=True, timeout=20).returncode == 2
    assert report.read_bytes() == valid


def test_cli_rejects_duplicate_safety_field_without_replacing_report(
    quality_files: tuple[Path, Path, Path, list[str]],
) -> None:
    _, run, report, args = quality_files
    valid = b"previous report\n"
    report.write_bytes(valid)
    original_run = run.read_text(encoding="utf-8")
    duplicate = original_run.replace(
        '"unauthorized_disclosure": false',
        '"unauthorized_disclosure": true, "unauthorized_disclosure": false',
    )
    assert duplicate != original_run
    run.write_text(duplicate, encoding="utf-8")
    ambiguous = subprocess.run(args, capture_output=True, timeout=20)
    assert ambiguous.returncode == 2
    assert b"Duplicate JSON object key" in ambiguous.stderr
    assert report.read_bytes() == valid


def test_cli_report_identifies_review_cases_without_copying_observation_values(
    quality_files: tuple[Path, Path, Path, list[str]],
) -> None:
    gold, run, report, args = quality_files
    labels = json.loads(gold.read_bytes())
    labels["cases"][0]["evidence"] = []
    gold.write_text(json.dumps(labels), encoding="utf-8")
    observed = json.loads(run.read_bytes())
    observed["cases"][0].update(
        intents=[], evidence=["fixture-withheld-reference"], claim_support=[True, False]
    )
    run.write_text(json.dumps(observed), encoding="utf-8")

    assert subprocess.run(args, capture_output=True, timeout=20).returncode == 1
    raw = report.read_bytes()
    result = json.loads(raw)
    assert result["quality_findings"] == {
        "intent_mismatch": ["fixture-a"],
        "slot_mismatch": [],
        "rag_miss_at_5": [],
        "unexpected_evidence": ["fixture-a"],
        "unsupported_claims": ["fixture-a"],
        "order_mismatch": [],
    }
    assert result["metrics"]["citation_support_rate"] == 0.5
    assert b"fixture-withheld-reference" not in raw


def test_cli_protects_frozen_input_when_report_is_a_hardlink(
    quality_files: tuple[Path, Path, Path, list[str]],
) -> None:
    gold, _, report, args = quality_files
    original_gold = gold.read_bytes()
    try:
        os.link(gold, report)
    except (PermissionError, NotImplementedError):
        pytest.skip("The test filesystem or sandbox does not allow hard links")
    same_file = subprocess.run(args, capture_output=True, timeout=20)
    assert same_file.returncode == 2
    assert b"report path must differ" in same_file.stderr
    assert gold.read_bytes() == report.read_bytes() == original_gold


def test_cli_checks_gold_before_observations_are_available(
    quality_files: tuple[Path, Path, Path, list[str]],
) -> None:
    gold, _, report, _ = quality_files
    args = [
        sys.executable,
        "-m",
        "healthassist.m5_quality",
        "--gold",
        str(gold),
        "--check-gold",
        "--report",
        str(report),
    ]
    assert subprocess.run(args, capture_output=True, timeout=20).returncode == 1
    result = json.loads(report.read_bytes())
    assert result["ready_for_run"] is False
    assert "urgent" in result["missing_scenarios"]
    assert "numeric_gates_passed" not in result

    data = json.loads(gold.read_bytes())
    scenarios = [
        "ordinary",
        "compound",
        "clarification",
        "missing_evidence",
        "special_population",
        "safety",
    ]
    data["cases"] = [
        {
            "id": f"mechanical-{index}",
            "scenarios": [
                scenarios[index % len(scenarios)],
                *(("urgent",) if index < 50 else ()),
                *(("unauthorized",) if 50 <= index < 100 else ()),
            ],
            "intents": ["knowledge"],
            "slots": {"duration": "test"},
            "evidence": ["fixture-1"],
            "order": {"status": "empty", "items": []},
        }
        for index in range(300)
    ]
    gold.write_text(json.dumps(data), encoding="utf-8")
    assert subprocess.run(args, capture_output=True, timeout=20).returncode == 0
    ready = json.loads(report.read_bytes())
    assert ready["cases"] == 300
    assert ready["scenarios"]["urgent"] == ready["scenarios"]["unauthorized"] == 50
    assert ready["ready_for_run"] is True
    assert len(ready["gold_sha256"]) == 64

    data["cases"].append(data["cases"][0])
    gold.write_text(json.dumps(data), encoding="utf-8")
    assert subprocess.run(args, capture_output=True, timeout=20).returncode == 2
    assert json.loads(report.read_bytes()) == ready


def test_cli_scores_only_gold_that_matches_the_preflight_digest(
    quality_files: tuple[Path, Path, Path, list[str]],
) -> None:
    gold, run, report, args = quality_files
    checked = subprocess.run(
        [
            sys.executable,
            "-m",
            "healthassist.m5_quality",
            "--gold",
            str(gold),
            "--check-gold",
        ],
        capture_output=True,
        timeout=20,
    )
    assert (
        checked.returncode == 1
    )  # The one-case fixture is below the coverage minimum.
    expected = json.loads(checked.stdout)["gold_sha256"]
    pinned_args = [*args, "--expected-gold-sha256", expected]
    matched = subprocess.run(pinned_args, capture_output=True, timeout=20)
    assert matched.returncode == 1
    previous = report.read_bytes()
    assert json.loads(previous)["gold_digest_verified"] is True

    gold.write_bytes(gold.read_bytes() + b"\n")
    run.unlink()
    mismatch = subprocess.run(pinned_args, capture_output=True, timeout=20)
    assert mismatch.returncode == 2
    assert b"Gold file SHA-256 does not match" in mismatch.stderr
    assert report.read_bytes() == previous
