import subprocess
import sys


def test_invalid_duration_is_rejected_before_starting_docker() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "examples.load_postgres", "--seconds", "0"],
        capture_output=True,
        check=False,
        timeout=20,
    )
    assert completed.returncode == 2
    assert b"--seconds" in completed.stderr


def test_shared_quota_option_validates_duration_before_starting_docker() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.load_postgres",
            "--shared-quota",
            "--seconds",
            "0",
        ],
        capture_output=True,
        check=False,
        timeout=20,
    )
    assert completed.returncode == 2
    assert b"--seconds must be a positive integer" in completed.stderr
