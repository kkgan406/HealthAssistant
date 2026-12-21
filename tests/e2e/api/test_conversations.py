from collections.abc import Callable
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

OWNER_B = UUID(int=2)
BASE = "/api/v1/conversations"


def test_owner_is_derived_from_authentication_and_isolation_is_persistent(
    app_factory: Callable[[], FastAPI],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-01 / T13. A second app instance uses the same persisted ownership."""
    with TestClient(app_factory()) as client:
        created = client.post(
            BASE,
            headers={**auth_a, "X-User-ID": str(OWNER_B)},
            json={"user_id": str(OWNER_B)},
        )
        assert created.status_code == 201
        thread_id = UUID(created.json()["thread_id"])
        assert created.json() == {"thread_id": str(thread_id)}
        assert created.headers["Cache-Control"] == "no-store"

    with TestClient(app_factory()) as client:
        owner = client.get(f"{BASE}/{thread_id}", headers=auth_a)
        other = client.get(f"{BASE}/{thread_id}", headers=auth_b)
        missing = client.get(f"{BASE}/{uuid4()}", headers=auth_b)
        assert owner.status_code == 200
        assert owner.json() == created.json()
        assert other.status_code == missing.status_code == 404
        assert other.json() == missing.json()
        assert other.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
def test_anonymous_or_invalid_identity_cannot_create_or_read(
    client: TestClient, headers: dict[str, str]
) -> None:
    for response in (
        client.post(BASE, headers=headers),
        client.get(f"{BASE}/{uuid4()}", headers=headers),
    ):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.headers["Cache-Control"] == "no-store"
