import json
import logging
import re
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from healthassist.main import create_app
from healthassist.telemetry import TRACE_LOGGER_NAME


def spans_for(caplog: pytest.LogCaptureFixture, trace_id: str) -> list[dict[str, Any]]:
    log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == TRACE_LOGGER_NAME
    ]
    return [entry for entry in log_entries if entry["trace_id"] == trace_id]


def test_health_text_and_http_identifiers_are_not_logged(
    client: TestClient, auth_a: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=TRACE_LOGGER_NAME)
    thread_id = client.post("/api/v1/conversations", headers=auth_a).json()["thread_id"]
    request_id = str(uuid4())
    path = f"/api/v1/conversations/{thread_id}/messages"
    response = client.post(
        f"{path}?debug=synthetic-query-secret",
        headers={
            **auth_a,
            "X-Trace-ID": "synthetic-forged-trace-id",
            "traceparent": "00-33333333333333333333333333333333-3333333333333333-01",
        },
        json={"message": "synthetic-private-health-text", "request_id": request_id},
    )
    assert response.status_code == 200
    trace_id = response.headers["X-Trace-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", trace_id)
    assert trace_id != "33333333333333333333333333333333"
    assert response.headers["X-Request-ID"] == request_id
    entries = {span["operation"]: span for span in spans_for(caplog, trace_id)}
    assert set(entries) == {"http.request", "risk.check", "dialogue.turn"}
    root = entries["http.request"]
    assert root["parent_span_id"] is None
    assert (
        root["attributes"]["http.route"] == "/api/v1/conversations/{thread_id}/messages"
    )
    assert root["attributes"]["http.response.status_code"] == 200
    assert entries["risk.check"]["parent_span_id"] == root["span_id"]
    assert entries["dialogue.turn"]["parent_span_id"] == root["span_id"]
    assert root["duration_ms"] >= 0

    for private in (
        "synthetic-private-health-text",
        auth_a["Authorization"],
        "synthetic-query-secret",
        "synthetic-forged-trace-id",
        thread_id,
        request_id,
    ):
        assert private not in caplog.text


def test_denied_and_successful_order_requests_trace_only_executed_work(
    client: TestClient, auth_a: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=TRACE_LOGGER_NAME)
    denied = client.get("/api/v1/orders", headers=auth_a)
    assert denied.status_code == 403
    denied_spans = spans_for(caplog, denied.headers["X-Trace-ID"])
    assert [span["operation"] for span in denied_spans] == ["http.request"]
    assert denied_spans[0]["outcome"] == "client_error"

    consent = "/api/v1/consents/order_personalization"
    assert (
        client.put(
            consent, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    orders = client.get("/api/v1/orders", headers=auth_a)
    assert orders.status_code == 200
    entries = {
        span["operation"]: span
        for span in spans_for(caplog, orders.headers["X-Trace-ID"])
    }
    assert set(entries) == {"http.request", "orders.read"}
    assert (
        entries["orders.read"]["parent_span_id"] == entries["http.request"]["span_id"]
    )


def test_unmatched_paths_and_unexpected_errors_stay_redacted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=TRACE_LOGGER_NAME)
    app = create_app()

    def fail() -> None:
        raise RuntimeError("synthetic-private-exception")

    app.add_api_route("/test-fault", fail)
    with TestClient(app) as client:
        missing = client.get("/synthetic-secret-path?secret=synthetic-secret-query")
        assert missing.status_code == 404
        missing_span = spans_for(caplog, missing.headers["X-Trace-ID"])[0]
        assert "http.route" not in missing_span["attributes"]
        invalid = client.post(
            "/api/v1/navigation", json={"message": {"value": "synthetic-invalid-body"}}
        )
        assert invalid.status_code == 422
        assert (
            spans_for(caplog, invalid.headers["X-Trace-ID"])[0]["outcome"]
            == "client_error"
        )
        failed = client.get("/test-fault")
        assert failed.status_code == 500
        assert failed.json() == {"detail": "服务暂不可用"}
        failed_span = spans_for(caplog, failed.headers["X-Trace-ID"])[0]
        assert failed_span["outcome"] == "server_error"
        assert failed_span["attributes"]["http.response.status_code"] == 500
    assert "synthetic-private-exception" not in caplog.text
    assert "synthetic-secret-path" not in caplog.text
    assert "synthetic-secret-query" not in caplog.text
    assert "synthetic-invalid-body" not in caplog.text


def test_order_database_failure_does_not_export_sql(
    client: TestClient,
    auth_a: dict[str, str],
    caplog: pytest.LogCaptureFixture,
    database_url: str,
) -> None:
    caplog.set_level(logging.INFO, logger=TRACE_LOGGER_NAME)
    consent = "/api/v1/consents/order_personalization"
    assert (
        client.put(
            consent, headers=auth_a, json={"granted": True, "expected_version": 0}
        ).status_code
        == 200
    )
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE order_items RENAME TO unavailable_items"
            )
    finally:
        engine.dispose()
    response = client.get("/api/v1/orders", headers=auth_a)
    assert response.status_code == 503
    entries = {
        span["operation"]: span
        for span in spans_for(caplog, response.headers["X-Trace-ID"])
    }
    assert entries["orders.read"]["outcome"] == "error"
    assert entries["http.request"]["outcome"] == "server_error"
    assert "order_items" not in caplog.text
    assert "SELECT" not in caplog.text
