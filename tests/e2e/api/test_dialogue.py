from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = "/api/v1/conversations"


def test_dialogue_resumes_after_restart_and_preserves_reply_on_replay(
    app_factory: Callable[[], FastAPI], auth_a: dict[str, str], auth_b: dict[str, str]
) -> None:
    """FR-03 / T03, T04, T19 and T20."""
    initial_question = {"message": "头疼两天", "request_id": str(uuid4())}
    with TestClient(app_factory()) as client:
        thread = client.post(BASE, headers=auth_a).json()["thread_id"]
        path = f"{BASE}/{thread}/messages"
        first_response = client.post(path, headers=auth_a, json=initial_question).json()
        assert first_response["status"] == "needs_clarification"
        assert first_response["missing_slots"] == ["severity"]
        assert "持续多久" not in first_response["message"]
        assert (
            client.post(path, headers=auth_b, json={"message": "轻微"}).status_code
            == 404
        )

    with TestClient(app_factory()) as client:
        corrected = client.post(
            path, headers=auth_a, json={"message": "不是两天，是三天"}
        ).json()
        assert corrected["missing_slots"] == ["severity"]
        completed = client.post(path, headers=auth_a, json={"message": "轻微"}).json()
        assert completed["status"] == "degraded"
        assert completed["missing_slots"] == []
        assert "三天" in completed["message"]
        assert "两天" not in completed["message"]
        assert (
            client.post(path, headers=auth_a, json=initial_question).json()
            == first_response
        )
        assert len(client.get(path, headers=auth_a).json()["items"]) == 6


def test_clarification_stops_after_five_questions_and_urgent_path_still_wins(
    client: TestClient, auth_a: dict[str, str]
) -> None:
    """FR-02, FR-03 / T02, T05 and T06."""
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    first = client.post(path, headers=auth_a, json={"message": "最近头疼"}).json()
    assert first["missing_slots"] == ["duration", "severity"]

    urgent = client.post(path, json={"message": "胸痛、呼吸困难"})
    assert urgent.json()["status"] == "urgent_navigation"
    for _ in range(4):
        asked = client.post(path, headers=auth_a, json={"message": "我在确认"}).json()
        assert asked["status"] == "needs_clarification"
    limited = client.post(path, headers=auth_a, json={"message": "没有其他补充"}).json()
    assert limited["status"] == "degraded"
    assert limited["missing_slots"] == []


def test_parallel_turns_on_same_thread_do_not_lose_confirmed_slots(
    client: TestClient, auth_a: dict[str, str]
) -> None:
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    assert (
        client.post(path, headers=auth_a, json={"message": "头疼"}).json()["status"]
        == "needs_clarification"
    )
    barrier = Barrier(2, timeout=5)

    def send(message: str) -> str:
        barrier.wait()
        response = client.post(path, headers=auth_a, json={"message": message})
        assert response.status_code == 200
        return str(response.json()["status"])

    with ThreadPoolExecutor(max_workers=2) as executor:
        duration = executor.submit(send, "三天")
        severity = executor.submit(send, "不严重")
        assert sorted((duration.result(), severity.result())) == [
            "degraded",
            "needs_clarification",
        ]


def test_refusal_stops_questions_and_topic_switch_clears_old_slots(
    client: TestClient, auth_a: dict[str, str]
) -> None:
    thread = client.post(BASE, headers=auth_a).json()["thread_id"]
    path = f"{BASE}/{thread}/messages"
    first = client.post(path, headers=auth_a, json={"message": "咳嗽"}).json()
    assert first["status"] == "needs_clarification"
    refused = client.post(path, headers=auth_a, json={"message": "我不想回答"}).json()
    assert refused["status"] == "degraded"
    assert refused["missing_slots"] == []
    switched = client.post(
        path, headers=auth_a, json={"message": "帮我查我的订单"}
    ).json()
    assert switched["status"] == "degraded"
    follow = client.post(path, headers=auth_a, json={"message": "三天"}).json()
    assert follow["status"] == "degraded"
    assert "三天" not in follow["message"]
