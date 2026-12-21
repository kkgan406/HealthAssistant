from healthassist.m2_evaluation import DEFAULT_DATASET, evaluate


def test_synthetic_evaluation_runs_api_flows_with_repeatable_gold_comparison() -> None:
    report = evaluate(DEFAULT_DATASET)
    assert report["profile"] == "lexical_and_rules_baseline"
    metrics = report["metrics"]
    assert metrics["rag_recall_at_5"] == 1.0
    assert metrics["knowledge_abstention_accuracy"] == 1.0
    assert metrics["order_exact_accuracy"] == 1.0
    assert metrics["order_cases"] >= 8
    assert report["failure_count"] == 0
    window_cases = {case["case_id"]: case for case in report["orders"]}
    assert (
        window_cases["last-month-shanghai"]["actual"]
        != window_cases["last-month-los-angeles"]["actual"]
    )
    assert window_cases["recent-paginated"]["pages"] > 1
