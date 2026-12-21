from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import OperationalError

from healthassist import consent_api

PROFILE = "/api/v1/profile"
CONSENT = "/api/v1/consents/long_term_profile"
ORDER_CONSENT = "/api/v1/consents/order_personalization"


def test_profile_requires_explicit_confirmation_and_independent_consent(
    client: TestClient, auth_a: dict[str, str], database_url: str
) -> None:
    """FR-01, FR-08 / T16."""
    payload = {
        "confirmed": True,
        "consent_version": 1,
        "expected_version": 0,
        "fields": {"allergy_status": "reported"},
    }
    assert client.get(PROFILE).status_code == 401
    assert (
        client.put(
            ORDER_CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    assert client.get(PROFILE, headers=auth_a).status_code == 403
    assert client.patch(PROFILE, headers=auth_a, json=payload).status_code == 403
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    invalid = client.patch(
        PROFILE, headers=auth_a, json={**payload, "confirmed": False}
    )
    assert invalid.status_code == 422
    assert "reported" not in invalid.text
    assert (
        client.patch(
            PROFILE, headers=auth_a, json={**payload, "fields": {"user_id": "other"}}
        ).status_code
        == 422
    )
    assert client.get(PROFILE, headers=auth_a).json()["fields"] == {}
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT COUNT(*) FROM user_profiles")
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_profile_persists_for_owner_and_corrects_without_reexposing_old_value(
    app_factory: Callable[[], FastAPI],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
    database_url: str,
) -> None:
    """FR-08 / UC-07, T17 (storage portion), T18, T20."""
    grant = {"granted": True, "expected_version": 0}
    payload = {
        "confirmed": True,
        "consent_version": 1,
        "expected_version": 0,
        "fields": {"age_band": "18_64", "allergy_status": "reported"},
    }
    with TestClient(app_factory()) as client:
        assert client.put(CONSENT, headers=auth_a, json=grant).status_code == 200
        assert client.put(CONSENT, headers=auth_b, json=grant).status_code == 200
        saved = client.patch(PROFILE, headers=auth_a, json=payload)
        assert saved.status_code == 200
        assert saved.headers["Cache-Control"] == "no-store"
        assert saved.json()["version"] == 1
        assert (
            client.patch(PROFILE, headers=auth_a, json=payload).json() == saved.json()
        )
        assert client.get(PROFILE, headers=auth_b).json()["fields"] == {}

    with TestClient(app_factory()) as client:
        assert client.get(PROFILE, headers=auth_a).json() == saved.json()
        update = {
            **payload,
            "expected_version": 1,
            "fields": {"allergy_status": "unknown"},
        }
        response = client.patch(PROFILE, headers=auth_a, json=update)
        assert response.json()["fields"] == {
            "age_band": "18_64",
            "allergy_status": "unknown",
        }
        assert response.json()["version"] == 2
        assert client.patch(PROFILE, headers=auth_a, json=payload).status_code == 409

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            ciphertext, version = connection.execute(
                text("SELECT encrypted_fields, version FROM user_profiles")
            ).one()
            assert b"unknown" not in ciphertext and b"18_64" not in ciphertext
            assert version == 2
    finally:
        engine.dispose()


def test_profile_withdrawal_and_delete_clear_values_and_reject_stale_writes(
    client: TestClient,
    auth_a: dict[str, str],
    database_url: str,
) -> None:
    """FR-01, FR-08 / UC-10, T18, T20, T27."""
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    payload = {
        "confirmed": True,
        "consent_version": 1,
        "expected_version": 0,
        "fields": {"allergy_status": "reported"},
    }
    assert client.patch(PROFILE, headers=auth_a, json=payload).status_code == 200
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": False, "expected_version": 1}
        ).status_code
        == 200
    )
    assert client.get(PROFILE, headers=auth_a).status_code == 403
    assert client.patch(PROFILE, headers=auth_a, json=payload).status_code == 403
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 2}
        ).status_code
        == 200
    )
    reopened = client.get(PROFILE, headers=auth_a).json()
    assert reopened["fields"] == {} and reopened["version"] == 2
    assert (
        client.patch(
            PROFILE, headers=auth_a, json={**payload, "expected_version": 2}
        ).status_code
        == 409
    )
    latest = {**payload, "expected_version": 2, "consent_version": 3}
    assert client.patch(PROFILE, headers=auth_a, json=latest).json()["version"] == 3
    deleted = client.delete(PROFILE, headers=auth_a, params={"expected_version": 3})
    assert deleted.json() == {"status": "deleted", "version": 4}
    assert (
        client.delete(PROFILE, headers=auth_a, params={"expected_version": 3}).json()
        == deleted.json()
    )
    assert client.patch(PROFILE, headers=auth_a, json=latest).status_code == 409
    assert client.get(PROFILE, headers=auth_a).json()["fields"] == {}
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            stored = connection.execute(
                text(
                    "SELECT encrypted_fields, confirmed_at, version FROM user_profiles"
                )
            ).one()
    finally:
        engine.dispose()
    assert stored == (None, None, 4)


def test_parallel_profile_updates_preserve_each_field_after_conflict_retry(
    client: TestClient,
    auth_a: dict[str, str],
) -> None:
    """FR-01, FR-08 / T20."""
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    start = Barrier(2, timeout=5)
    updates = {"age_band": "65_plus"}, {"allergy_status": "unknown"}

    def write(fields: dict[str, str], version: int) -> int:
        return client.patch(
            PROFILE,
            headers=auth_a,
            json={
                "confirmed": True,
                "consent_version": 1,
                "expected_version": version,
                "fields": fields,
            },
        ).status_code

    def concurrent_write(fields: dict[str, str]) -> int:
        start.wait()
        return write(fields, 0)

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(concurrent_write, updates))
    assert sorted(statuses) == [200, 409]
    assert write(updates[statuses.index(409)], 1) == 200
    assert client.get(PROFILE, headers=auth_a).json()["fields"] == {
        "age_band": "65_plus",
        "allergy_status": "unknown",
    }


def test_profile_cleanup_failure_rolls_back_withdrawal_and_allows_retry(
    client: TestClient,
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-01, FR-08 / T27. A cleanup failure cannot leave a partial withdrawal."""
    assert (
        client.put(
            CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    saved = client.patch(
        PROFILE,
        headers=auth_a,
        json={
            "confirmed": True,
            "consent_version": 1,
            "expected_version": 0,
            "fields": {"allergy_status": "reported"},
        },
    )
    assert saved.status_code == 200
    cleanup = consent_api.clear_revoked_profile

    def interrupted(connection: Connection, user_id: UUID) -> None:
        cleanup(connection, user_id)
        raise OperationalError(None, None, RuntimeError("synthetic cleanup failure"))

    revoke = {"granted": False, "expected_version": 1}
    with monkeypatch.context() as patch:
        patch.setattr(consent_api, "clear_revoked_profile", interrupted)
        assert client.put(CONSENT, headers=auth_a, json=revoke).status_code == 503
        assert client.get(CONSENT, headers=auth_a).json()["version"] == 1
        assert client.get(PROFILE, headers=auth_a).json() == saved.json()
    assert client.put(CONSENT, headers=auth_a, json=revoke).json()["version"] == 2
    assert client.get(PROFILE, headers=auth_a).status_code == 403
