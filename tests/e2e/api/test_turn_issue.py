from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine


def test_m6_t02_saves_only_a_category_for_the_owned_turn(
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
    turn = f"{messages}/{request_id}"
    engine = create_engine(database_url)
    try:

        def migrate(target: str, *, downgrade: bool = False) -> None:
            with engine.connect() as connection:
                config = Config("alembic.ini")
                config.attributes["connection"] = connection
                (command.downgrade if downgrade else command.upgrade)(config, target)

        migrate("0012", downgrade=True)
        client.post(
            messages,
            headers=auth_a,
            json={
                "message": "最近头疼两天",
                "request_id": request_id,
            },
        ).raise_for_status()
        client.put(
            f"{turn}/rating", headers=auth_a, json={"rating": "helpful"}
        ).raise_for_status()
        history = client.get(messages, headers=auth_a).raise_for_status().json()
        migrate("head")

        issue = f"{turn}/issue"
        selected = {"category": "citation"}
        assert client.put(issue, json=selected).status_code == 401
        forbidden = client.put(issue, headers=auth_b, json=selected)
        missing = client.put(
            f"{messages}/{uuid4()}/issue", headers=auth_a, json=selected
        )
        assert forbidden.status_code == missing.status_code == 404
        assert forbidden.json() == missing.json()
        for invalid in ({"category": "other"}, {**selected, "text": "合成文本"}):
            assert client.put(issue, headers=auth_a, json=invalid).status_code == 422

        for category in ("citation", "citation", "orders"):
            result = client.put(
                issue, headers=auth_a, json={"category": category}
            ).raise_for_status()
            assert result.json() == {"category": category}
            assert result.headers["Cache-Control"] == "no-store"
        assert client.get(messages, headers=auth_a).raise_for_status().json() == history
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT rating, issue_category FROM conversation_turns"
            ).all() == [("helpful", "orders")]
    finally:
        engine.dispose()
