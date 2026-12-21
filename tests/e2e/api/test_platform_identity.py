from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from healthassist import platform_identity
from healthassist.main import create_app
from healthassist.platform_identity import configured_identity


def test_platform_subject_controls_access_to_conversations(
    monkeypatch: pytest.MonkeyPatch,
    database_url: str,
    platform_settings: dict[str, str],
    platform_jwks: list[dict[str, str]],
    issue_platform_token: Callable[..., str],
) -> None:
    """FR-01 and the cross-account ownership portion of T13."""
    monkeypatch.setattr(
        platform_identity, "read_jwks", lambda _: {"keys": platform_jwks}
    )
    app = create_app(
        database_url=database_url, identity=configured_identity(platform_settings)
    )
    auth_a = {"Authorization": f"Bearer {issue_platform_token()}"}
    auth_b = {
        "Authorization": f"Bearer {issue_platform_token(subject='synthetic-owner-b')}"
    }
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/conversations", headers={**auth_a, "X-User-ID": "other"}
        )
        assert created.status_code == 201
        path = f"/api/v1/conversations/{created.json()['thread_id']}"
        assert client.get(path, headers=auth_a).status_code == 200
        assert client.get(path, headers=auth_b).status_code == 404
        wrong_audience = issue_platform_token(claims={"aud": "other"})
        invalid = client.get(
            path, headers={"Authorization": f"Bearer {wrong_audience}"}
        )
        assert invalid.status_code == 401
        assert invalid.headers["WWW-Authenticate"] == "Bearer"


def test_platform_outage_is_sanitized_and_never_blocks_urgent_navigation(
    monkeypatch: pytest.MonkeyPatch,
    platform_settings: dict[str, str],
    issue_platform_token: Callable[..., str],
) -> None:
    requests: list[str] = []

    def unavailable(url: str) -> dict[str, object]:
        requests.append(url)
        raise httpx.ConnectError("synthetic-private-provider-error")

    monkeypatch.setattr(platform_identity, "read_jwks", unavailable)
    app = create_app(identity=configured_identity(platform_settings))
    headers = {"Authorization": f"Bearer {issue_platform_token()}"}
    with TestClient(app) as client:
        path = "/api/v1/conversations/00000000-0000-0000-0000-000000000001/messages"
        urgent = client.post(path, json={"message": "胸痛、呼吸困难"}, headers=headers)
        assert urgent.json()["status"] == "urgent_navigation"
        assert not requests
        failed = client.post("/api/v1/conversations", headers=headers)
        assert failed.status_code == 503
        assert failed.json() == {"detail": "身份认证暂不可用"}
        assert failed.headers["Cache-Control"] == "no-store"
        assert "synthetic-private-provider-error" not in failed.text
        assert len(requests) == 1
