from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from healthassist.main import create_app

CONVERSATIONS = "/api/v1/conversations"


def test_message_replay_and_encrypted_history_survive_restart(
    app_factory: Callable[[], FastAPI],
    database_url: str,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-01 / T13 and T20."""
    request_id = str(uuid4())
    message = "合成演示消息-持久化"
    payload = {"message": message, "request_id": request_id}
    with TestClient(app_factory()) as client:
        created = client.post(CONVERSATIONS, headers=auth_a)
        path = f"{CONVERSATIONS}/{created.json()['thread_id']}/messages"
        sent = client.post(path, headers=auth_a, json=payload)
        assert sent.status_code == 200
        assert sent.json()["status"] == "degraded"
        assert sent.headers["X-Request-ID"] == sent.json()["request_id"] == request_id
        assert sent.headers["Cache-Control"] == "no-store"
    with TestClient(app_factory()) as client:
        replay = client.post(path, headers=auth_a, json=payload)
        assert replay.status_code == 200
        assert replay.json() == sent.json()
        conflict = client.post(
            path, headers=auth_a, json={**payload, "message": "其他演示内容"}
        )
        assert conflict.status_code == 409
        assert client.post(path, headers=auth_b, json=payload).status_code == 404
        assert client.get(path, headers=auth_b).status_code == 404
        assert client.get(path).status_code == 401

        history = client.get(path, headers=auth_a)
        assert history.status_code == 200
        assert history.headers["Cache-Control"] == "no-store"
        items = history.json()["items"]
        assert [item["role"] for item in items] == ["user", "assistant"]
        assert [item["content"] for item in items] == [message, sent.json()["message"]]
        assert {item["request_id"] for item in items} == {request_id}

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT user_content, assistant_content FROM conversation_turns")
            ).all()
        assert len(rows) == 1
        user_content, assistant_content = rows[0]
        assert message.encode() not in user_content
        assert sent.json()["message"].encode() not in assistant_content
    finally:
        engine.dispose()


def test_concurrent_identical_messages_are_stored_once(
    client: TestClient, auth_a: dict[str, str]
) -> None:
    created = client.post(CONVERSATIONS, headers=auth_a)
    path = f"{CONVERSATIONS}/{created.json()['thread_id']}/messages"
    payload = {"message": "合成演示消息-并发", "request_id": str(uuid4())}
    start = Barrier(2, timeout=5)

    def send() -> dict:
        start.wait()
        response = client.post(path, headers=auth_a, json=payload)
        assert response.status_code == 200
        return response.json()

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.submit(send), executor.submit(send)
        assert first.result() == second.result()
    assert len(client.get(path, headers=auth_a).json()["items"]) == 2


def test_urgent_navigation_bypasses_credentials_and_storage() -> None:
    path = f"{CONVERSATIONS}/{uuid4()}/messages"
    with TestClient(create_app()) as client:
        response = client.post(
            path,
            headers={"Authorization": "Bearer invalid"},
            json={"message": "胸痛、呼吸困难"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "urgent_navigation"
        assert response.json()["request_id"] == response.headers["X-Request-ID"]
        assert client.post(path, json={"message": "合成演示消息"}).status_code == 401


def test_history_returns_latest_turns_and_does_not_store_urgent_input(
    client: TestClient, auth_a: dict[str, str]
) -> None:
    created = client.post(CONVERSATIONS, headers=auth_a)
    path = f"{CONVERSATIONS}/{created.json()['thread_id']}/messages"
    assert client.get(path, headers=auth_a).json() == {"items": []}
    for index in range(26):
        response = client.post(
            path, headers=auth_a, json={"message": f"合成轮次 {index}"}
        )
        assert response.status_code == 200
        assert response.headers["X-Request-ID"] == response.json()["request_id"]
    urgent = client.post(path, headers=auth_a, json={"message": "胸痛、呼吸困难"})
    assert urgent.json()["status"] == "urgent_navigation"

    history = client.get(path, headers=auth_a).json()["items"]
    assert [entry["content"] for entry in history if entry["role"] == "user"] == [
        f"合成轮次 {index}" for index in range(1, 26)
    ]
