import json
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from healthassist.dialogue import DialogueCheckpoint
from healthassist.identity import DemoIdentity
from healthassist.main import create_app


def test_http_restart_reuses_encrypted_graph_pause(database_url: str) -> None:
    token = uuid4().hex
    key = Fernet.generate_key()
    auth = {"Authorization": f"Bearer {token}"}
    initial_question = "头疼，合成输入只供测试"
    identity = DemoIdentity({UUID(int=1): token})
    with TestClient(
        create_app(database_url=database_url, identity=identity, message_key=key)
    ) as client:
        thread_id = client.post("/api/v1/conversations", headers=auth).json()[
            "thread_id"
        ]
        path = f"/api/v1/conversations/{thread_id}/messages"
        initial = client.post(
            path, json={"message": initial_question}, headers=auth
        ).json()
        assert initial["status"] == "needs_clarification"

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            encrypted = connection.execute(
                text("SELECT dialogue_checkpoint FROM conversation_turns")
            ).scalar_one()
        cleartext = Fernet(key).decrypt(encrypted)
        assert b"graph_pause" not in encrypted
        assert initial_question.encode() not in cleartext
        paused = DialogueCheckpoint.model_validate_json(cleartext).graph_pause
        assert paused is not None and paused.thread_id == UUID(thread_id)
    finally:
        engine.dispose()

    payload = {"message": "两天，轻微", "request_id": str(uuid4())}
    with TestClient(
        create_app(database_url=database_url, identity=identity, message_key=key)
    ) as client:
        resumed = client.post(path, json=payload, headers=auth)
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "degraded"
        assert "两天" in resumed.json()["message"]
        assert client.post(path, json=payload, headers=auth).json() == resumed.json()
        assert len(client.get(path, headers=auth).json()["items"]) == 4


@pytest.mark.parametrize("legacy", [True, False])
def test_legacy_snapshot_resumes_and_invalid_archive_never_advances(
    database_url: str, legacy: bool
) -> None:
    token = uuid4().hex
    key = Fernet.generate_key()
    cipher = Fernet(key)
    auth = {"Authorization": f"Bearer {token}"}
    identity = DemoIdentity({UUID(int=1): token})
    with TestClient(
        create_app(database_url=database_url, identity=identity, message_key=key)
    ) as client:
        thread_id = client.post("/api/v1/conversations", headers=auth).json()[
            "thread_id"
        ]
        path = f"/api/v1/conversations/{thread_id}/messages"
        assert (
            client.post(path, json={"message": "头疼"}, headers=auth).status_code == 200
        )
        engine = create_engine(database_url)
        try:
            with engine.begin() as connection:
                encrypted = connection.execute(
                    text("SELECT dialogue_checkpoint FROM conversation_turns")
                ).scalar_one()
                snapshot = json.loads(cipher.decrypt(encrypted))
                if legacy:
                    snapshot.pop("graph_pause")
                else:
                    snapshot["graph_pause"]["checkpoint"].pop("channel_versions")
                connection.execute(
                    text(
                        "UPDATE conversation_turns SET dialogue_checkpoint = :checkpoint"
                    ),
                    {"checkpoint": cipher.encrypt(json.dumps(snapshot).encode())},
                )
        finally:
            engine.dispose()
        response = client.post(path, json={"message": "两天"}, headers=auth)
        if legacy:
            assert response.status_code == 200
            assert response.json()["missing_slots"] == ["severity"]
        else:
            assert response.status_code == 503
            assert "channel_versions" not in response.text
            assert len(client.get(path, headers=auth).json()["items"]) == 2
