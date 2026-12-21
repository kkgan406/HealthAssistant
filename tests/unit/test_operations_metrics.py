from healthassist.operations_metrics import OperationalMetrics


def test_health_probes_do_not_count_as_business_requests_or_failures() -> None:
    """FR-09 / T23."""
    metrics = OperationalMetrics(clock=lambda: 0)
    for _ in range(3):
        for path, status in (("/health/live", 200), ("/health/ready", 503)):
            metrics.observe(
                "http.request",
                {"http.route": path, "http.response.status_code": status},
                "server_error" if status == 503 else "success",
            )
    assert metrics.snapshot()["counts"] == []
    assert metrics.snapshot()["alerts"] == []
    assert 'healthassist_failures_total{kind="http",name="other"} 0' in (
        metrics.prometheus_text()
    )


def test_fault_alert_threshold_and_expiration_use_the_same_window() -> None:
    """FR-09 / T23."""
    now = 0.0
    metrics = OperationalMetrics(clock=lambda: now)
    labels = {
        "http.route": "/api/v1/knowledge/search",
        "http.response.status_code": 503,
    }
    metrics.observe("http.request", labels, "server_error")
    metrics.observe("http.request", labels, "server_error")
    assert metrics.snapshot()["alerts"] == []
    now = 240
    metrics.observe("http.request", labels, "server_error")
    assert metrics.snapshot()["alerts"] == [
        {
            "kind": "http",
            "name": "/api/v1/knowledge/search",
            "failures": 3,
        }
    ]
    now = 300
    assert metrics.snapshot()["alerts"] == []
    assert metrics.snapshot()["counts"] == [
        {
            "kind": "http",
            "name": "/api/v1/knowledge/search",
            "result": "503",
            "count": 1,
        }
    ]


def test_metrics_coalesce_unrecognized_routes_and_reject_unrecognized_tools() -> None:
    """FR-09 / T23."""
    metrics = OperationalMetrics(clock=lambda: 0)
    metrics.observe("synthetic-untrusted-tool", {}, "error")
    metrics.observe(
        "http.request",
        {
            "http.route": "/synthetic-private-path",
            "http.response.status_code": 404,
        },
        "client_error",
    )
    assert metrics.snapshot()["counts"] == [
        {
            "kind": "http",
            "name": "other",
            "result": "404",
            "count": 1,
        }
    ]


def test_prometheus_counters_outlive_the_local_window_and_exclude_scrapes() -> None:
    now = 0
    metrics = OperationalMetrics(clock=lambda: now)
    zero = 'healthassist_failures_total{kind="tool",name="orders.plan"} 0'
    assert zero in metrics.prometheus_text()
    metrics.observe("orders.plan", {}, "error")
    metrics.observe(
        "http.request",
        {
            "http.route": "/api/v1/admin/metrics/prometheus",
            "http.response.status_code": 403,
        },
        "client_error",
    )
    now = 600
    assert metrics.snapshot()["counts"] == []
    body = metrics.prometheus_text()
    assert 'healthassist_failures_total{kind="tool",name="orders.plan"} 1' in body
    assert (
        'healthassist_events_total{kind="tool",name="orders.plan",result="error"} 1'
        in body
    )
    assert 'result="403"' not in body
