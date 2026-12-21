import pytest

from healthassist.consent import ConsentState


@pytest.mark.parametrize(
    ("state", "granted", "expected_version", "accepted"),
    [
        (ConsentState(), False, 0, True),
        (ConsentState(True, 1), True, 0, True),
        (ConsentState(False, 2), False, 1, True),
        (ConsentState(False, 2), True, 0, False),
        (ConsentState(True, 3), True, 0, False),
        (ConsentState(True, 3), False, 3, False),
        (ConsentState(True, 3), True, 4, False),
    ],
)
def test_unchanged_consent_only_accepts_current_value_or_immediate_replay(
    state: ConsentState, granted: bool, expected_version: int, accepted: bool
) -> None:
    """FR-01 / T20 and T27."""
    assert state.accepts_unchanged(granted, expected_version) is accepted
