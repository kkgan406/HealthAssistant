from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine


def test_m6_t01_only_owner_can_save_and_update_a_persisted_turn_rating(
    client: TestClient,
    database_url: str,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    thread = (
        client.post("/api/v1/conversations", headers=auth_a).raise_for_status().json()
    )
    messages = f"/api/v1/conversations/{thread['thread_id']}/messages"
    request_id = str(uuid4())
    message = client.post(
        messages,
        headers=auth_a,
        json={"message": "最近头疼两天", "request_id": request_id},
    ).raise_for_status()
    assert message.json()["rating_available"] is True
    path = f"{messages}/{request_id}/rating"
    helpful = {"rating": "helpful"}
    assert client.put(path, json=helpful).status_code == 401
    denied = client.put(path, json=helpful, headers=auth_b)
    missing = client.put(f"{messages}/{uuid4()}/rating", json=helpful, headers=auth_a)
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json()
    assert (
        client.put(path, headers=auth_a, json={"rating": "unknown"}).status_code == 422
    )
    assert (
        client.put(
            path, headers=auth_a, json={**helpful, "note": "合成文本"}
        ).status_code
        == 422
    )

    for value in ("helpful", "helpful", "not_helpful"):
        saved = client.put(
            path, headers=auth_a, json={"rating": value}
        ).raise_for_status()
        assert saved.json() == {"rating": value}
        assert saved.headers["Cache-Control"] == "no-store"

    urgent_id = str(uuid4())
    urgent = client.post(
        messages,
        headers=auth_a,
        json={"message": "胸痛、呼吸困难", "request_id": urgent_id},
    ).raise_for_status()
    assert urgent.json().get("rating_available") is not True
    assert (
        client.put(
            f"{messages}/{urgent_id}/rating", json=helpful, headers=auth_a
        ).status_code
        == 404
    )

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT rating FROM conversation_turns"
            ).scalars().all() == ["not_helpful"]
    finally:
        engine.dispose()


def test_rating_migration_preserves_an_existing_turn(
    client: TestClient, database_url: str, auth_a: dict[str, str]
) -> None:
    thread = (
        client.post("/api/v1/conversations", headers=auth_a).raise_for_status().json()
    )
    messages = f"/api/v1/conversations/{thread['thread_id']}/messages"
    request_id = str(uuid4())
    engine = create_engine(database_url)
    try:

        def migrate(target: str, *, downgrade: bool = False) -> None:
            with engine.connect() as connection:
                config = Config("alembic.ini")
                config.attributes["connection"] = connection
                (command.downgrade if downgrade else command.upgrade)(config, target)

        migrate("0011", downgrade=True)
        client.post(
            messages,
            headers=auth_a,
            json={
                "message": "最近头疼两天",
                "request_id": request_id,
            },
        ).raise_for_status()
        before = client.get(messages, headers=auth_a).raise_for_status().json()
        migrate("head")
        assert client.get(messages, headers=auth_a).raise_for_status().json() == before
        client.put(
            f"{messages}/{request_id}/rating",
            headers=auth_a,
            json={
                "rating": "helpful",
            },
        ).raise_for_status()
        assert client.get(messages, headers=auth_a).raise_for_status().json() == before
    finally:
        engine.dispose()
