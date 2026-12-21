from uuid import UUID

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from healthassist.identity import DemoIdentity
from healthassist.main import create_app
from healthassist.query_limits import QueryRateLimiter

BASE = "/api/v1/conversations"
ANSWER = "/api/v1/knowledge/answer"
NAVIGATION = "/api/v1/navigation"
URGENT = "胸痛、呼吸困难"


def test_shared_public_quota_rejects_normal_work_but_keeps_guidance(
    database_url: str,
) -> None:
    now = 5.0
    app = create_app(
        database_url=database_url,
        query_limiter=QueryRateLimiter(public_limit=1, clock=lambda: now),
    )
    with TestClient(app) as client:
        assert client.post(ANSWER, json={"query": "合成资料"}).status_code == 200
        blocked = client.post(
            NAVIGATION,
            json={"message": "合成普通问题"},
            headers={"X-Forwarded-For": "192.0.2.10"},
        )
        assert blocked.status_code == 429
        assert blocked.headers["Retry-After"] == "55"
        assert blocked.headers["Cache-Control"] == "no-store"
        assert "合成普通问题" not in blocked.text
        assert client.get(f"/api/v1/evidence/{UUID(int=1)}").status_code == 429
        assert (
            client.post(
                "/api/v1/knowledge/search", json={"query": "合成资料"}
            ).status_code
            == 429
        )
        for url, field in ((ANSWER, "query"), (NAVIGATION, "message")):
            urgent = client.post(url, json={field: URGENT})
            assert urgent.status_code == 200
            assert urgent.json()["status"] == "urgent_navigation"
        now = 60
        assert (
            client.post(NAVIGATION, json={"message": "合成普通问题"}).status_code == 200
        )


def test_account_quota_is_shared_across_routes_without_writing_blocked_turn(
    database_url: str,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    app = create_app(
        database_url=database_url,
        identity=DemoIdentity(
            {
                UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
                UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
            }
        ),
        message_key=Fernet.generate_key(),
        query_limiter=QueryRateLimiter(user_limit=1, clock=lambda: 12),
    )
    with TestClient(app) as client:
        a = client.post(BASE, headers=auth_a).json()["thread_id"]
        b = client.post(BASE, headers=auth_b).json()["thread_id"]
        path_a, path_b = f"{BASE}/{a}/messages", f"{BASE}/{b}/messages"
        turn = {"message": "最近头疼"}
        assert client.post(path_a, headers=auth_a, json=turn).status_code == 200
        assert client.post(path_a, headers=auth_a, json=turn).status_code == 429
        assert client.get("/api/v1/orders", headers=auth_a).status_code == 429
        assert (
            client.post(
                "/api/v1/orders/query",
                headers=auth_a,
                json={"question": "我最近买过什么？"},
            ).status_code
            == 429
        )
        assert client.post(path_b, headers=auth_b, json=turn).status_code == 200
        assert client.get("/api/v1/orders", headers=auth_b).status_code == 429
        assert client.get("/api/v1/orders").status_code == 401
        urgent = client.post(path_a, headers=auth_a, json={"message": URGENT})
        assert urgent.json()["status"] == "urgent_navigation"
        order_guidance = client.post(
            "/api/v1/orders/query", headers=auth_a, json={"question": URGENT}
        )
        assert order_guidance.json()["status"] == "urgent_navigation"
        assert len(client.get(path_a, headers=auth_a).json()["items"]) == 2
        assert len(client.get(path_b, headers=auth_b).json()["items"]) == 2
