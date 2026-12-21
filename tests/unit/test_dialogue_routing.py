import pytest

from healthassist.dialogue import LookupKind, classify_lookup


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("什么是订单状态？", "knowledge"),
        ("上个月买过什么？", "orders"),
        ("嗓子疼，上次买的药还能吃吗？", "compound"),
        ("上回买的药能否服用？", "compound"),
        ("头疼两天", None),
    ],
)
def test_route_separates_public_topic_purchase_and_symptom(
    message: str, expected: LookupKind | None
) -> None:
    assert classify_lookup(message) == expected
