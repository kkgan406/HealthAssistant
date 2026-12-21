from healthassist.telemetry import safe_trace_attributes


def test_trace_fields_are_allowlisted() -> None:
    attributes = {
        "http.request.method": "POST",
        "http.route": "/api/v1/conversations/{thread_id}/messages",
        "http.response.status_code": 403,
        "url.path": "/api/v1/conversations/private-path",
        "url.query": "secret-query-value",
        "authorization": "secret-bearer-token",
        "exception.message": "raw-private-exception",
    }

    assert safe_trace_attributes(attributes) == {
        "http.request.method": "POST",
        "http.route": "/api/v1/conversations/{thread_id}/messages",
        "http.response.status_code": 403,
    }


def test_unknown_http_method_and_invalid_status_are_sanitized() -> None:
    assert safe_trace_attributes(
        {"http.request.method": "secret text", "http.response.status_code": "200"}
    ) == {"http.request.method": "OTHER"}
