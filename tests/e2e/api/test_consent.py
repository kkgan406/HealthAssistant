from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

ORDER = "/api/v1/consents/order_personalization"
PROFILE = "/api/v1/consents/long_term_profile"


def test_consent_is_independent_and_old_grant_cannot_undo_withdrawal(
    client: TestClient,
    auth_a: dict[str, str],
    auth_b: dict[str, str],
    database_url: str,
) -> None:
    """FR-01 / T16, T20 and T27."""
    default = client.get(ORDER, headers=auth_a)
    assert default.status_code == 200
    assert default.json() == {
        "scope": "order_personalization",
        "granted": False,
        "version": 0,
    }
    assert default.headers["Cache-Control"] == "no-store"

    grant = {"granted": True, "expected_version": 0}
    assert client.put(ORDER, headers=auth_a, json=grant).json()["version"] == 1
    assert client.get(ORDER, headers=auth_b).json() == default.json()
    assert client.get(PROFILE, headers=auth_a).json()["granted"] is False
    assert client.put(PROFILE, headers=auth_a, json=grant).json()["granted"] is True
    assert client.put(ORDER, headers=auth_a, json=grant).json()["version"] == 1

    withdrawal = {"granted": False, "expected_version": 1}
    assert client.put(ORDER, headers=auth_a, json=withdrawal).json()["version"] == 2
    replay = client.put(ORDER, headers=auth_a, json=grant)
    assert replay.status_code == 409
    assert client.put(ORDER, headers=auth_a, json=withdrawal).json()["version"] == 2
    assert client.get(ORDER, headers=auth_a).json()["granted"] is False
    assert client.get(PROFILE, headers=auth_a).json()["granted"] is True

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            events = connection.execute(
                text(
                    "SELECT scope, version FROM consent_events ORDER BY scope, version"
                )
            ).all()
    finally:
        engine.dispose()
    assert events == [
        ("long_term_profile", 1),
        ("order_personalization", 1),
        ("order_personalization", 2),
    ]


def test_unauthenticated_and_invalid_changes_are_rejected(
    client: TestClient, auth_a: dict[str, str], auth_b: dict[str, str]
) -> None:
    grant = {"granted": True, "expected_version": 0}
    assert client.get(ORDER).status_code == 401
    assert client.put(ORDER, json=grant).status_code == 401
    assert (
        client.put(
            ORDER, headers=auth_a, json={**grant, "user_id": "other"}
        ).status_code
        == 422
    )
    assert (
        client.put(ORDER, headers=auth_a, json={**grant, "granted": "true"}).status_code
        == 422
    )
    assert (
        client.put(
            ORDER, headers=auth_a, json={**grant, "expected_version": -1}
        ).status_code
        == 422
    )
    assert (
        client.put("/api/v1/consents/all", headers=auth_a, json=grant).status_code
        == 422
    )
    assert client.get(ORDER, headers=auth_a).json()["version"] == 0
    assert client.get(ORDER, headers=auth_b).json()["version"] == 0


def test_concurrent_identical_grants_use_the_same_version(
    client: TestClient, auth_a: dict[str, str]
) -> None:
    start = Barrier(2, timeout=5)

    def grant() -> tuple[int, int]:
        start.wait()
        response = client.put(
            ORDER, headers=auth_a, json={"granted": True, "expected_version": 0}
        )
        return response.status_code, response.json().get("version", 0)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(grant)
        second = executor.submit(grant)
        assert first.result() == second.result() == (200, 1)


def test_failed_history_write_rolls_back_state_and_allows_retry(
    client: TestClient, auth_a: dict[str, str], database_url: str
) -> None:
    engine = create_engine(database_url)
    grant = {"granted": True, "expected_version": 0}
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER reject_consent_event BEFORE INSERT ON consent_events "
                "BEGIN SELECT RAISE(ABORT, 'simulated history write failure'); END"
            )
        response = client.put(ORDER, headers=auth_a, json=grant)
        assert response.status_code == 503
        assert "simulated" not in response.text
        assert client.get(ORDER, headers=auth_a).json()["version"] == 0
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER reject_consent_event")
        assert client.put(ORDER, headers=auth_a, json=grant).json()["version"] == 1
    finally:
        engine.dispose()
