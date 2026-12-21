import pytest

from healthassist.model_control import ModelControlState


@pytest.mark.parametrize(
    ("enabled", "current", "admitted", "allowed"),
    [(True, 0, 0, True), (False, 1, 0, False), (True, 2, 0, False), (True, 2, 2, True)],
)
def test_external_model_results_require_the_same_enabled_revision(
    enabled: bool, current: int, admitted: int, allowed: bool
) -> None:
    """FR-02, FR-09 / T06, T26."""
    assert ModelControlState(enabled, current).allows(admitted) is allowed
