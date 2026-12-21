import json
import re
import subprocess
from os import environ
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest


def test_compose_gateway_serves_same_origin_users_and_api() -> None:
    origin = environ.get("HEALTHASSIST_COMPOSE_TEST_ORIGIN")
    token = environ.get("HEALTHASSIST_COMPOSE_TEST_TOKEN")
    if not origin or not token:
        pytest.skip("Requires a dedicated running Compose example")
    assert urlsplit(origin).hostname == "127.0.0.1", (
        "Use the isolated local Compose gateway"
    )
    with httpx.Client(base_url=origin, timeout=10, trust_env=False) as client:
        public = client.get("/").raise_for_status()
        assert "text/html" in public.headers["Content-Type"]
        assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', public.text)
        assert assets and any(path.endswith(".js") for path in assets)
        for asset in assets:
            assert client.get(asset).raise_for_status().content
        for path in ("/admin", "/admin/"):
            assert client.get(path).raise_for_status().content == public.content
        assert client.get("/missing-page").status_code == 404
        missing = client.get("/api/v1/missing")
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Not Found"
        urgent = client.post("/api/v1/navigation", json={"message": "胸痛、呼吸困难"})
        assert urgent.raise_for_status().json()["status"] == "urgent_navigation"
        conversations = "/api/v1/conversations"
        assert client.post(conversations).status_code == 401
        auth = {"Authorization": f"Bearer {token}"}
        opened = client.post(conversations, headers=auth).raise_for_status().json()
        assert (
            client.get(
                f"{conversations}/{opened['thread_id']}", headers=auth
            ).status_code
            == 200
        )
        consent = "/api/v1/consents/order_personalization"
        state = client.get(consent, headers=auth).raise_for_status().json()
        client.put(
            consent,
            headers=auth,
            json={"granted": True, "expected_version": state["version"]},
        ).raise_for_status()
        orders = client.get("/api/v1/orders", headers=auth).raise_for_status().json()
        assert [order["product_name"] for order in orders["items"]] == ["合成商品 A"]


def test_compose_gateway_uses_only_trusted_client_address() -> None:
    origin = environ.get("HEALTHASSIST_COMPOSE_TEST_ORIGIN")
    project = environ.get("HEALTHASSIST_COMPOSE_PROXY_TEST_PROJECT")
    if not origin or not project:
        pytest.skip(
            "Requires a disposable Compose project with a one-request public quota"
        )
    assert urlsplit(origin).hostname == "127.0.0.1"
    path = "/api/v1/navigation"
    ordinary = {"message": "synthetic ordinary question"}
    with httpx.Client(base_url=origin, timeout=10, trust_env=False) as client:
        assert client.post(path, json=ordinary).status_code == 200
        refused = client.post(
            path,
            json=ordinary,
            headers={"X-Forwarded-For": "192.0.2.10", "Forwarded": "for=192.0.2.10"},
        )
        assert refused.status_code == 429
        assert "Retry-After" in refused.headers
        urgent = client.post(path, json={"message": "胸痛、呼吸困难"})
        assert urgent.raise_for_status().json()["status"] == "urgent_navigation"

    script = """
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

opener = build_opener(ProxyHandler({}))

def status(host, forwarded=None):
    headers = {"Content-Type": "application/json"}
    if forwarded is not None:
        headers["X-Forwarded-For"] = forwarded
    request = Request(host + "/api/v1/navigation", data=b'{"message":"synthetic ordinary question"}', headers=headers)
    try:
        with opener.open(request, timeout=5) as response:
            return response.status
    except HTTPError as error:
        return error.code

via_gateway = status("http://web")
assert via_gateway == 200, f"Second network client received {via_gateway}"
direct = status("http://api:8000", forwarded="192.0.2.20")
assert direct == 429, f"Untrusted peer's forwarded address changed its quota: {direct}"
"""
    check = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            f"{project}_edge",
            "python:3.12-slim",
            "python",
            "-c",
            script,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert check.returncode == 0, check.stderr


def test_m6_t05_compose_gateway_flushes_progress_before_the_query_finishes() -> None:
    origin = environ.get("HEALTHASSIST_COMPOSE_TEST_ORIGIN")
    token = environ.get("HEALTHASSIST_COMPOSE_TEST_TOKEN")
    if (
        not origin
        or not token
        or environ.get("HEALTHASSIST_COMPOSE_STREAMING_TEST") != "1"
    ):
        pytest.skip("Requires the isolated Compose streaming fixture")
    assert urlsplit(origin).hostname == "127.0.0.1"
    auth = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=origin, timeout=3, trust_env=False) as client:
        base = "/api/v1/conversations"
        thread = client.post(base, headers=auth).raise_for_status().json()["thread_id"]
        consent = "/api/v1/consents/order_personalization"
        current = client.get(consent, headers=auth).raise_for_status().json()
        client.put(
            consent,
            headers=auth,
            json={"granted": True, "expected_version": current["version"]},
        ).raise_for_status()
        request = {"request_id": str(uuid4()), "message": "我最近买过什么？"}
        path = f"{base}/{thread}/messages"
        event_headers = {**auth, "Accept": "application/x-ndjson"}
        with client.stream(
            "POST", path, headers=event_headers, json=request
        ) as response:
            response.raise_for_status()
            assert response.headers["Content-Type"].startswith("application/x-ndjson")
            assert response.headers["X-Request-ID"] == request["request_id"]
            frames = response.iter_lines()
            assert json.loads(next(frames)) == {"type": "progress", "stage": "lookup"}
            # Keep the real query blocked until the gateway has delivered progress.
            client.post(
                "/api/v1/_streaming_test/release", headers=auth
            ).raise_for_status()
            final = json.loads(next(frames))
            assert list(frames) == []
        assert final["type"] == "result"
        assert final["result"]["status"] == "completed"
        assert [
            item["product_name"] for item in final["result"]["lookup"]["orders"]
        ] == ["合成商品 A"]
        assert (
            client.post(path, headers=auth, json=request).raise_for_status().json()
            == final["result"]
        )
        urgent = client.post(
            path, headers=event_headers, json={"message": "胸痛、呼吸困难"}
        ).raise_for_status()
        assert urgent.headers["Content-Type"].startswith("application/json")
        assert urgent.json()["status"] == "urgent_navigation"
