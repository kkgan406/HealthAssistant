from examples.load_demo import Sample, summarize


def test_report_counts_failures_degradations_and_full_response_time() -> None:
    samples = [
        Sample("knowledge", 12.0, "success", "http_200"),
        Sample("knowledge", 24.0, "degraded", "http_200", "knowledge:unavailable"),
        Sample("knowledge", 11_000.0, "error", "http_504"),
    ]

    report = summarize(samples, elapsed_seconds=2)
    assert report["requests_per_second"] == 1.5
    assert report["error_rate"] == report["degraded_rate"] == 1 / 3
    assert report["over_10s"] == 1
    assert report["by_scenario"]["knowledge"]["latency_ms"] == {
        "p50": 24.0,
        "p95": 11_000.0,
        "p99": 11_000.0,
    }
    assert report["outcomes"] == {"success": 1, "degraded": 1, "error": 1}
    assert report["response_codes"] == {"http_200": 2, "http_504": 1}
    assert report["by_scenario"]["knowledge"]["degradation_reasons"] == {
        "knowledge:unavailable": 1
    }


def test_empty_report_keeps_latency_and_rates_undefined() -> None:
    report = summarize([], elapsed_seconds=1)
    assert report["requests_per_second"] == 0
    assert report["error_rate"] is None
    assert report["by_scenario"] == {}


def test_scenario_p95_targets_are_inclusive_and_use_unrounded_latency() -> None:
    """T24. Acceptance uses each scenario's own latency target."""
    samples = [
        Sample("knowledge", 3000, "success", "http_200"),
        Sample("compound", 5000, "success", "http_200"),
        Sample("urgent", 500, "success", "http_200"),
    ]
    report = summarize(samples, elapsed_seconds=10)
    assert report["p95_checks"] == {
        "knowledge": {"limit_ms": 3000, "status": "passed"},
        "compound": {"limit_ms": 5000, "status": "passed"},
        "urgent": {"limit_ms": 500, "status": "passed"},
    }
    assert report["passed"]

    exceeded = summarize(
        [*samples, Sample("urgent", 500.0001, "success", "http_200")],
        elapsed_seconds=10,
    )
    assert exceeded["p95_checks"]["urgent"]["status"] == "exceeded"
    assert exceeded["over_10s"] == 0
    assert not exceeded["passed"]


def test_missing_scenarios_and_existing_failures_block_load_acceptance() -> None:
    report = summarize([Sample("knowledge", 10, "success", "http_200")], 1)
    assert report["p95_checks"]["compound"]["status"] == "missing"
    assert not report["passed"]

    report = summarize(
        [
            Sample("knowledge", 10, "success", "http_200"),
            Sample("compound", 10, "degraded", "http_200", "orders:unavailable"),
            Sample("urgent", 10, "success", "http_200"),
        ],
        1,
    )
    assert all(check["status"] == "passed" for check in report["p95_checks"].values())
    assert not report["passed"]


def test_dual_instance_report_requires_measured_traffic_on_both_instances() -> None:
    """T24. Success on the primary cannot establish two-instance coverage."""
    samples = [
        Sample("knowledge", 10, "success", "http_200"),
        Sample("compound", 10, "success", "http_200"),
        Sample("urgent", 10, "success", "http_200"),
    ]
    assert summarize(samples, 1)["requests_by_instance"] == {"primary": 3}
    primary_only = summarize(samples, 1, requests_by_instance={"primary": 3, "peer": 0})
    assert primary_only["requests_by_instance"] == {"primary": 3, "peer": 0}
    assert not primary_only["passed"]
    dual = summarize(samples, 1, requests_by_instance={"primary": 2, "peer": 1})
    assert dual["passed"]
