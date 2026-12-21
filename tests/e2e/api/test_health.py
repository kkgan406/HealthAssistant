from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, create_engine

from healthassist import health_api
from healthassist.main import create_app


def test_guest_mode_is_live_and_ready_without_database() -> None:
    with TestClient(create_app()) as client:
        for path, status in (("/health/live", "live"), ("/health/ready", "ready")):
            response = client.get(path)
            assert response.status_code == 200
            assert response.json() == {"status": status}
            assert response.headers["Cache-Control"] == "no-store"
        assert "/health/ready" not in client.get("/openapi.json").json()["paths"]


@pytest.mark.parametrize("missing_store", ["application", "orders"])
def test_missing_tables_affect_readiness_but_keep_urgent_navigation_available(
    database_url: str, tmp_path: Path, missing_store: str
) -> None:
    """FR-02 / T06, FR-10 / T24."""
    empty_url = f"sqlite:///{(tmp_path / 'unmigrated.sqlite3').as_posix()}"
    application = create_app(
        database_url=empty_url if missing_store == "application" else database_url,
        order_database_url=empty_url if missing_store == "orders" else database_url,
    )
    with TestClient(application) as client:
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready"}
        assert response.headers["Cache-Control"] == "no-store"
        assert client.get("/health/live").status_code == 200
        urgent = client.post("/api/v1/navigation", json={"message": "胸痛、呼吸困难"})
        assert urgent.status_code == 200
        assert urgent.json()["status"] == "urgent_navigation"


def test_readiness_recovers_when_required_order_column_is_restored(
    client: TestClient, database_url: str
) -> None:
    assert client.get("/health/ready").json() == {"status": "ready"}
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE products RENAME COLUMN name TO old_name"
            )
        assert client.get("/health/ready").status_code == 503
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE products RENAME COLUMN old_name TO name"
            )
        assert client.get("/health/ready").status_code == 200
    finally:
        engine.dispose()


def test_slow_database_check_times_out_without_starting_another_check(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, release = Event(), Event()
    check_tables = health_api._check_tables
    attempts: list[Engine] = []

    def delayed_check(engine: Engine, tables: tuple[Table, ...]) -> None:
        attempts.append(engine)
        started.set()
        release.wait(timeout=2)
        check_tables(engine, tables)

    monkeypatch.setattr(health_api, "_check_tables", delayed_check)
    monkeypatch.setattr(health_api, "READINESS_TIMEOUT_SECONDS", 0.2, raising=False)
    with TestClient(create_app(database_url=database_url)) as client:
        try:
            assert client.get("/health/ready").status_code == 503
            assert started.is_set()
            assert client.get("/health/live").status_code == 200
            assert client.get("/health/ready").status_code == 503
            assert len(attempts) == 1
        finally:
            release.set()
