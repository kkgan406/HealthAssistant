import os
import subprocess
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from secrets import token_hex, token_urlsafe
from time import monotonic, sleep
from uuid import UUID

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
PROMETHEUS_IMAGE = "prom/prometheus:v3.5.0"
ALERTMANAGER_IMAGE = "prom/alertmanager:v0.28.1"
DOWN_ALERT = "HealthAssistMetricsTargetDown"
RECEIVER_URL = "https://ops-webhook.example.invalid/healthassist-alerts"
WEBHOOK_RECORDER = """
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

notifications = []

class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/healthassist-alerts":
            self.send_error(404)
            return
        body = self.rfile.read(int(self.headers["Content-Length"]))
        notifications.append(json.loads(body))
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(notifications).encode())

HTTPServer(("0.0.0.0", 8080), Receiver).serve_forever()
"""


def start_delivery(
    docker: Callable[..., str],
    cleanup: ExitStack,
    network: str,
    api_image: str,
    tmp_path: Path,
) -> httpx.Client:
    receiver = docker(
        "run",
        "-d",
        "--pull=never",
        "--network",
        network,
        "--network-alias",
        "webhook",
        "--publish",
        "127.0.0.1::8080",
        "--entrypoint",
        "python",
        api_image,
        "-c",
        WEBHOOK_RECORDER,
    )
    cleanup.callback(docker, "rm", "-fv", receiver)
    config = tmp_path / "alertmanager.yml"
    config.write_text(
        (ROOT / "examples/alertmanager.yml")
        .read_text(encoding="utf-8")
        .replace(RECEIVER_URL, "http://webhook:8080/healthassist-alerts"),
        encoding="utf-8",
    )
    manager = docker(
        "create",
        "--pull=never",
        "--network",
        network,
        "--network-alias",
        "alertmanager",
        ALERTMANAGER_IMAGE,
        "--config.file=/etc/alertmanager/healthassist.yml",
        "--cluster.listen-address=",
    )
    cleanup.callback(docker, "rm", "-fv", manager)
    docker("cp", str(config), f"{manager}:/etc/alertmanager/healthassist.yml")
    docker("start", manager)
    binding = docker("port", receiver, "8080/tcp")
    assert binding.startswith("127.0.0.1:")
    return cleanup.enter_context(
        httpx.Client(base_url=f"http://{binding}", timeout=3, trust_env=False)
    )


@pytest.mark.parametrize(
    ("alert", "receiver"),
    [
        (DOWN_ALERT, "healthassist-ops"),
        ("HealthAssistRepeatedFailure", "healthassist-ops"),
        ("UnrelatedAlert", "unrouted"),
    ],
)
def test_alertmanager_selects_only_healthassist_alerts(
    alert: str, receiver: str
) -> None:
    if not os.environ.get("HEALTHASSIST_ALERTMANAGER_E2E"):
        pytest.skip("Requires the locally available Alertmanager image")
    result = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--mount",
            f"type=bind,source={ROOT / 'examples'},target=/examples,readonly",
            "--entrypoint",
            "/bin/amtool",
            ALERTMANAGER_IMAGE,
            "config",
            "routes",
            "test",
            "--config.file=/examples/alertmanager.yml",
            f"--verify.receivers={receiver}",
            f"alertname={alert}",
        ],
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert result.returncode == 0, result.stderr + result.stdout


@pytest.mark.parametrize("with_delivery", [False, True], ids=["scrape", "delivery"])
def test_live_prometheus_observes_target_down_and_recovers(
    tmp_path: Path, with_delivery: bool
) -> None:
    """FR-09 / T23. Exercise authenticated collection and real alert state."""
    api_image = os.environ.get("HEALTHASSIST_PROMETHEUS_API_IMAGE")
    if not api_image:
        pytest.skip("Requires Docker and a locally built HealthAssistant API image")
    if with_delivery and not os.environ.get("HEALTHASSIST_ALERTMANAGER_E2E"):
        pytest.skip("Requires the locally available Alertmanager image")
    tag = f"healthassist-metrics-{token_hex(6)}"
    token = token_urlsafe(32)

    def docker(*args: str) -> str:
        result = subprocess.run(
            ["docker", *args],
            env={**os.environ, "HEALTHASSIST_DEMO_TOKEN_A": token},
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr.replace(token, "[redacted]")
        return result.stdout.strip()

    credentials = tmp_path / "metrics-token"
    credentials.write_text(token + "\n", encoding="utf-8")
    config = tmp_path / "prometheus-test.yml"
    monitor_config = """global:
  scrape_interval: 2s
  scrape_timeout: 1s
  evaluation_interval: 2s
rule_files: [healthassist-alerts.yml]
scrape_configs:
  - job_name: healthassist
    metrics_path: /api/v1/admin/metrics/prometheus
    follow_redirects: false
    authorization:
      credentials_file: /etc/prometheus/metrics-token
    static_configs:
      - targets: [api-a:8000, api-b:8000]
"""
    if with_delivery:
        example = (ROOT / "examples/prometheus.yml").read_text(encoding="utf-8")
        assert "alertmanager.example.invalid:9093" in example
        monitor_config = (
            example.replace("15s", "2s")
            .replace(
                "  evaluation_interval: 2s",
                "  evaluation_interval: 2s\n  scrape_timeout: 1s",
            )
            .replace("scheme: https", "scheme: http")
            .replace("prometheus-alerts.yml", "healthassist-alerts.yml")
            .replace(
                "/run/secrets/healthassist_metrics_token",
                "/etc/prometheus/metrics-token",
            )
            .replace("healthassist-worker-a.example.invalid:443", "api-a:8000")
            .replace("healthassist-worker-b.example.invalid:443", "api-b:8000")
            .replace("alertmanager.example.invalid:9093", "alertmanager:9093")
        )
    config.write_text(monitor_config, encoding="utf-8")

    with ExitStack() as cleanup:
        network = docker("network", "create", tag)
        cleanup.callback(docker, "network", "rm", network)
        webhook = (
            start_delivery(docker, cleanup, network, api_image, tmp_path)
            if with_delivery
            else None
        )
        apis = {}
        for name in ("api-a", "api-b"):
            container = docker(
                "run",
                "-d",
                "--pull=never",
                "--network",
                network,
                "--network-alias",
                name,
                "--env",
                "HEALTHASSIST_DEMO_TOKEN_A",
                "--env",
                f"HEALTHASSIST_METRICS_READER_IDS={UUID(int=1)}",
                api_image,
            )
            apis[name] = container
            cleanup.callback(docker, "rm", "-fv", container)

        monitor = docker(
            "create",
            "--pull=never",
            "--network",
            network,
            "--publish",
            "127.0.0.1::9090",
            PROMETHEUS_IMAGE,
            "--config.file=/etc/prometheus/prometheus-test.yml",
        )
        cleanup.callback(docker, "rm", "-fv", monitor)
        docker("cp", str(credentials), f"{monitor}:/etc/prometheus/metrics-token")
        docker("cp", str(config), f"{monitor}:/etc/prometheus/prometheus-test.yml")
        docker(
            "cp",
            str(ROOT / "examples/prometheus-alerts.yml"),
            f"{monitor}:/etc/prometheus/healthassist-alerts.yml",
        )
        docker("start", monitor)
        binding = docker("port", monitor, "9090/tcp")
        assert binding.startswith("127.0.0.1:")

        with httpx.Client(
            base_url=f"http://{binding}", timeout=3, trust_env=False
        ) as client:

            def targets() -> dict[str, str]:
                response = client.get(
                    "/api/v1/query", params={"query": 'up{job="healthassist"}'}
                )
                return {
                    row["metric"]["instance"]: row["value"][1]
                    for row in response.raise_for_status().json()["data"]["result"]
                }

            def alert_states() -> dict[str, str]:
                response = client.get("/api/v1/alerts").raise_for_status()
                return {
                    row["labels"]["instance"]: row["state"]
                    for row in response.json()["data"]["alerts"]
                    if row["labels"]["alertname"] == DOWN_ALERT
                }

            def deliveries() -> dict[str, str]:
                assert webhook is not None
                notifications = webhook.get("/").raise_for_status().json()
                return {
                    row["labels"]["instance"]: row["status"]
                    for notification in notifications
                    for row in notification["alerts"]
                    if row["labels"]["alertname"] == DOWN_ALERT
                }

            def await_state(
                read: Callable[[], dict[str, str]],
                expected: dict[str, str],
                timeout: float = 20,
            ) -> None:
                deadline = monotonic() + timeout
                last = None
                while monotonic() < deadline:
                    try:
                        last = read()
                        if last == expected:
                            return
                    except httpx.HTTPError:
                        pass
                    sleep(0.5)
                assert last == expected, read.__name__

            await_state(targets, {"api-a:8000": "1", "api-b:8000": "1"})
            await_state(alert_states, {})
            rejected_credentials = tmp_path / "invalid-token"
            rejected_credentials.write_text(token_urlsafe(32) + "\n", encoding="utf-8")
            docker(
                "cp",
                str(rejected_credentials),
                f"{monitor}:/etc/prometheus/metrics-token",
            )
            await_state(targets, {"api-a:8000": "0", "api-b:8000": "0"})
            active = client.get("/api/v1/targets").raise_for_status().json()
            errors = [row["lastError"] for row in active["data"]["activeTargets"]]
            assert len(errors) == 2 and all("401" in error for error in errors)
            await_state(
                alert_states, {"api-a:8000": "pending", "api-b:8000": "pending"}
            )
            docker("cp", str(credentials), f"{monitor}:/etc/prometheus/metrics-token")
            await_state(targets, {"api-a:8000": "1", "api-b:8000": "1"})
            await_state(alert_states, {})
            if webhook is not None:
                await_state(deliveries, {})
            docker("stop", apis["api-b"])
            await_state(targets, {"api-a:8000": "1", "api-b:8000": "0"})
            await_state(alert_states, {"api-b:8000": "pending"})
            await_state(alert_states, {"api-b:8000": "firing"}, timeout=80)
            if webhook is not None:
                await_state(deliveries, {"api-b:8000": "firing"}, timeout=50)
            docker("start", apis["api-b"])
            await_state(targets, {"api-a:8000": "1", "api-b:8000": "1"})
            await_state(alert_states, {})
            if webhook is not None:
                await_state(deliveries, {"api-b:8000": "resolved"}, timeout=65)
