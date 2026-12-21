import pytest
from fastapi.testclient import TestClient

from healthassist.main import app


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer invalid-demo-token"}]
)
def test_urgent_visitor_needs_no_login_or_consultation_context(
    headers: dict[str, str],
) -> None:
    """UC-05 / T06. A first message can bypass login and clarification."""
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/navigation", json={"message": "胸痛、呼吸困难"}, headers=headers
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "urgent_navigation"
    assert payload["risk_level"] == "urgent"
    assert "立即联系当地急救服务" in payload["message"]
    assert payload["citations"] == []
    assert payload["missing_slots"] == []
    assert "胸痛、呼吸困难" not in response.text
    assert response.headers["X-Request-ID"] == payload["request_id"]
    assert response.headers["Cache-Control"] == "no-store"


def test_unmatched_message_does_not_claim_safety() -> None:
    with TestClient(app) as client:
        response = client.post("/api/v1/navigation", json={"message": "最近头疼"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["risk_level"] == "information_insufficient"
    assert payload["degraded"] is True
    assert "演示" in payload["message"]


@pytest.mark.parametrize("message", ["", "   ", "x" * 2001])
def test_invalid_input_is_rejected_without_echo(message: str) -> None:
    with TestClient(app) as client:
        response = client.post("/api/v1/navigation", json={"message": message})

    assert response.status_code == 422
    assert response.json() == {"detail": "请求参数有误"}
