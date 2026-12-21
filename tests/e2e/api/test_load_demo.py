import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from examples import load_postgres
from examples.load_demo import LoadReport, LoadSettings, run_load
from examples.run_demo import build_demo, prepare_database
from healthassist.identity import DemoIdentity
from healthassist.main import create_app
from healthassist.m2_evaluation import FixtureOrderPlanner


@pytest.mark.parametrize("model_enabled", [True, False])
def test_load_uses_demo_http_routes_and_checks_both_compound_branches(
    tmp_path: Path,
    model_enabled: bool,
) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>Demo</title>", encoding="utf-8")
    app, tokens = build_demo(tmp_path / "demo.sqlite3", dist)

    async def measure() -> LoadReport:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://demo"
        ) as client:
            return await run_load(
                client, tokens, LoadSettings(workers=6, seconds=0.2, interval=60)
            )

    with TestClient(app) as demo:
        if not model_enabled:
            demo.put(
                "/api/v1/admin/model-control",
                headers={"Authorization": f"Bearer {tokens['operator']}"},
                json={"enabled": False, "expected_version": 0},
            ).raise_for_status()
        report = asyncio.run(measure())

    expected = {"success": 6} if model_enabled else {"success": 4, "degraded": 2}
    reasons = {} if model_enabled else {"knowledge:completed,orders:unavailable": 2}
    assert report["outcomes"] == expected
    assert report["response_codes"] == {"http_200": 6}
    assert set(report["by_scenario"]) == {"knowledge", "compound", "urgent"}
    assert report["by_scenario"]["compound"]["requests"] == 2
    assert report["by_scenario"]["compound"]["degradation_reasons"] == reasons


@pytest.mark.parametrize(
    ("workers", "urgent_delay", "urgent_result", "exit_code"),
    [(3, 0, "passed", 0), (3, 0.6, "exceeded", 1), (1, 0, "missing", 1)],
)
def test_load_command_uses_p95_targets_over_real_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    workers: int,
    urgent_delay: float,
    urgent_result: str,
    exit_code: int,
) -> None:
    """T24. Successful HTTP responses alone cannot pass a load check."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>Demo</title>", encoding="utf-8")
    app, tokens = build_demo(tmp_path / "demo.sqlite3", dist)
    token_file = tmp_path / "tokens.txt"
    token_file.write_text(
        f"user_a={tokens['user_a']}\nuser_b={tokens['user_b']}\n", encoding="utf-8"
    )

    if urgent_delay:

        @app.middleware("http")
        async def delay_navigation(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            if request.url.path == "/api/v1/navigation":
                await asyncio.sleep(urgent_delay)
            return await call_next(request)

    monkeypatch.setattr(load_postgres, "WORKERS", workers)
    status = load_postgres.run_benchmark(app, token_file, seconds=1)
    report = json.loads(capfd.readouterr().out)
    assert status == exit_code
    assert report["response_codes"] == {"http_200": workers}
    assert report["over_10s"] == 0
    assert report["p95_checks"]["urgent"] == {"limit_ms": 500, "status": urgent_result}
    assert report["passed"] == (exit_code == 0)


def test_load_command_measures_both_instances_over_http(
    tmp_path: Path,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """T24. A session opened on the primary can be queried on the peer."""
    url = prepare_database(tmp_path / "shared.sqlite3")
    tokens = [
        headers["Authorization"].removeprefix("Bearer ") for headers in (auth_a, auth_b)
    ]
    identity = DemoIdentity({UUID(int=i): token for i, token in enumerate(tokens, 1)})
    token_file = tmp_path / "tokens.txt"
    token_file.write_text(f"user_a={tokens[0]}\nuser_b={tokens[1]}\n", encoding="utf-8")
    message_key = Fernet.generate_key()

    def app() -> FastAPI:
        return create_app(
            database_url=url,
            order_database_url=url,
            identity=identity,
            message_key=message_key,
            order_planner=FixtureOrderPlanner(),
        )

    peer = app()
    peer_requests: list[str] = []

    @peer.middleware("http")
    async def observe_peer_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method == "POST":
            peer_requests.append(request.url.path)
        return await call_next(request)

    monkeypatch.setattr(load_postgres, "WORKERS", 6)
    status = load_postgres.run_benchmark(app(), token_file, seconds=1, peer=peer)
    report = json.loads(capfd.readouterr().out)
    assert status == 0
    assert report["requests_by_instance"] == {"primary": 3, "peer": 3}
    assert report["outcomes"] == {"success": 6}
    assert report["by_scenario"]["compound"]["requests"] == 2
    assert len(peer_requests) == 3
    assert "/api/v1/knowledge/answer" in peer_requests
    assert "/api/v1/navigation" in peer_requests
    assert any(path.endswith("/messages") for path in peer_requests)
