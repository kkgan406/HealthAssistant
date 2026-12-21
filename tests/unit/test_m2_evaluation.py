from healthassist.m2_evaluation import exact_order_match, recall_at_five


def test_recall_counts_unique_gold_passages_present_in_first_five() -> None:
    gold = [("guide", "v2", "a"), ("guide", "v2", "b")]
    noise = ("other", "v1", "z")
    assert recall_at_five(gold, [gold[0], gold[0], noise, noise, noise, gold[1]]) == 0.5
    assert recall_at_five([], [noise]) is None


def test_order_result_comparison_preserves_counts_and_detects_http_failure() -> None:
    first, second = (101, "合成 A", "completed"), (102, "合成 B", "pending")
    assert exact_order_match(
        200, "completed", "completed", [first, second], [second, first]
    )
    assert not exact_order_match(
        200, "completed", "completed", [first, second], [first, first]
    )
    assert not exact_order_match(503, "empty", None, [], [])
    assert not exact_order_match(200, "empty", "unsupported", [], [])
