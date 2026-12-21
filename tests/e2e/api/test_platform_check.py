import json
import socket
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from healthassist import platform_identity
from healthassist.main import create_app


def test_platform_check_runs_readonly_role_and_ownership_matrix(
    tmp_path: Path,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    platform_settings: dict[str, str],
    platform_jwks: list[dict[str, str]],
    issue_platform_token: Callable[..., str],
) -> None:
    monkeypatch.setattr(
        platform_identity, "read_jwks", lambda _: {"keys": platform_jwks}
    )
    identity = platform_identity.configured_identity(platform_settings)
    tokens = {
        role: issue_platform_token(subject=f"synthetic-{role}")
        for role in ("user", "reviewer", "operator")
    }
    reviewer = identity.authenticate(tokens["reviewer"])
    operator = identity.authenticate(tokens["operator"])
    assert reviewer is not None and operator is not None

    def build() -> FastAPI:
        return create_app(
            database_url=database_url,
            identity=identity,
            knowledge_reviewers={reviewer},
            operations_admins={operator},
        )

    with TestClient(build()) as client:
        thread = (
            client.post(
                "/api/v1/conversations",
                headers={"Authorization": f"Bearer {tokens['user']}"},
            )
            .raise_for_status()
            .json()["thread_id"]
        )

    ready = Event()
    app = build()

    class Server(uvicorn.Server):
        async def startup(self, sockets=None) -> None:
            await super().startup(sockets)
            ready.set()

    credentials = tmp_path / "credentials.json"
    credentials.write_text(json.dumps(tokens), encoding="utf-8")
    with socket.socket() as sock, ThreadPoolExecutor(max_workers=1) as worker:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        server = Server(uvicorn.Config(app, log_config=None, ws="none"))
        running = worker.submit(server.run, sockets=[sock])
        try:
            assert ready.wait(10) and server.started
            command = [
                sys.executable,
                "-m",
                "examples.check_platform",
                "--base-url",
                f"http://127.0.0.1:{port}",
                "--credentials",
                str(credentials),
                "--thread-id",
                thread,
            ]
            passed = subprocess.run(command, capture_output=True, timeout=20)
            assert passed.returncode == 0
            report = json.loads(passed.stdout)
            assert report["passed"] and len(report["checks"]) == 11
            credentials.write_text(
                json.dumps({**tokens, "operator": "synthetic-invalid"}),
                encoding="utf-8",
            )
            refused = subprocess.run(command, capture_output=True, timeout=20)
            assert refused.returncode == 1
            assert not json.loads(refused.stdout)["passed"]
            for result in (passed, refused):
                for credential in (*tokens.values(), "synthetic-invalid"):
                    assert credential.encode() not in result.stdout + result.stderr
        finally:
            server.should_exit = True
            running.result(timeout=15)
