"""Operator entry points for local delivery and quality evaluation."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHELL = shutil.which("pwsh") or shutil.which("powershell")
pytestmark = pytest.mark.skipif(SHELL is None, reason="Requires PowerShell")


def run_script(name: str, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    assert SHELL is not None
    return subprocess.run(
        [
            SHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts" / name),
            "-PythonPath",
            sys.executable,
            *arguments,
        ],
        cwd=ROOT.parent,
        capture_output=True,
        timeout=60,
    )


def test_baseline_script_runs_from_another_directory_and_writes_report(
    tmp_path: Path,
) -> None:
    report = tmp_path / "reports with spaces" / "baseline.json"
    result = run_script("evaluate.ps1", "-Report", str(report))
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    score = json.loads(report.read_text(encoding="utf-8"))
    assert score["failure_count"] == 0
    assert score["release_quality_evidence"] is False
    assert score["metrics"]["order_cases"] >= 8


def test_baseline_script_preserves_report_on_invalid_dataset(tmp_path: Path) -> None:
    report = tmp_path / "baseline.json"
    report.write_text("previous result", encoding="utf-8")
    result = run_script(
        "evaluate.ps1",
        "-Dataset",
        str(tmp_path / "missing.json"),
        "-Report",
        str(report),
    )
    assert result.returncode == 2
    assert report.read_text(encoding="utf-8") == "previous result"


def test_quality_script_preserves_failed_gate_exit_status(tmp_path: Path) -> None:
    gold = tmp_path / "gold.json"
    report = tmp_path / "quality" / "preflight.json"
    gold.write_text(
        json.dumps(
            {
                "dataset_id": "script-fixture",
                "intent_labels": ["knowledge"],
                "cases": [
                    {
                        "id": "sample-a",
                        "scenarios": ["ordinary"],
                        "intents": ["knowledge"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    result = run_script(
        "evaluate.ps1", "-Mode", "Quality", "-Gold", str(gold), "-Report", str(report)
    )
    assert result.returncode == 1
    score = json.loads(report.read_text(encoding="utf-8"))
    assert score["dataset_id"] == "script-fixture"
    assert len(score["gold_sha256"]) == 64
    run = tmp_path / "run.json"
    run.write_text(
        json.dumps(
            {
                "dataset_id": "script-fixture",
                "build_id": "build-a",
                "corpus_id": "corpus-a",
                "model_profile": "test-double",
                "cases": [
                    {
                        "id": "sample-a",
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
    scoring = run_script(
        "evaluate.ps1",
        "-Mode",
        "Quality",
        "-Gold",
        str(gold),
        "-Run",
        str(run),
        "-ExpectedGoldSha256",
        score["gold_sha256"],
        "-Report",
        str(report),
    )
    assert scoring.returncode == 1
    scored = json.loads(report.read_text(encoding="utf-8"))
    assert scored["gold_digest_verified"] is True
    assert scored["numeric_gates_passed"] is False


def test_quality_script_requires_gold(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    result = run_script("evaluate.ps1", "-Mode", "Quality", "-Report", str(report))
    assert result.returncode == 2
    assert not report.exists()


def test_start_script_rejects_invalid_port_before_starting() -> None:
    result = run_script("start.ps1", "-Port", "0", "-SkipBuild")
    assert result.returncode != 0
    assert b"Port" in result.stderr
