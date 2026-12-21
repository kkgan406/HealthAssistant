from collections.abc import Iterator

import pytest

from healthassist.consent import ConsentState
from healthassist.orders import OrderAccessDenied, order_consent


def test_ungranted_access_never_fetches_order_data() -> None:
    with pytest.raises(OrderAccessDenied):
        with order_consent(ConsentState):
            pytest.fail("Order storage must not be accessed without consent")


@pytest.mark.parametrize("latest", [ConsentState(False, 2), ConsentState(True, 3)])
def test_order_result_is_discarded_when_consent_changes(latest: ConsentState) -> None:
    states: Iterator[ConsentState] = iter((ConsentState(True, 1), latest))

    with pytest.raises(OrderAccessDenied):
        with order_consent(lambda: next(states)):
            pass


def test_stable_consent_allows_order_result() -> None:
    with order_consent(lambda: ConsentState(True, 1)) as check_version:
        check_version()
