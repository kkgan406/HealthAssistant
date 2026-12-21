from datetime import UTC, date, datetime

import pytest

from healthassist.orders_query import (
    OrderPeriod,
    OrderPlan,
    OrderWindow,
    resolve_window,
)

NOW = datetime(2026, 3, 1, 0, 15, tzinfo=UTC)


def test_last_month_uses_users_local_calendar() -> None:
    assert resolve_window(
        OrderPeriod.LAST_MONTH, "Asia/Shanghai", None, None, NOW
    ) == OrderWindow(
        datetime(2026, 1, 31, 16, tzinfo=UTC),
        datetime(2026, 2, 28, 16, tzinfo=UTC),
    )
    assert resolve_window(
        OrderPeriod.LAST_MONTH, "America/Los_Angeles", None, None, NOW
    ) == OrderWindow(
        datetime(2026, 1, 1, 8, tzinfo=UTC),
        datetime(2026, 2, 1, 8, tzinfo=UTC),
    )


def test_custom_day_is_inclusive_and_accounts_for_daylight_saving() -> None:
    day = date(2026, 3, 8)
    assert resolve_window(
        OrderPeriod.CUSTOM, "America/Los_Angeles", day, day, NOW
    ) == OrderWindow(
        datetime(2026, 3, 8, 8, tzinfo=UTC),
        datetime(2026, 3, 9, 7, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    ("period", "timezone", "date_from", "date_to"),
    [
        (OrderPeriod.LAST_MONTH, "Unknown/Zone", None, None),
        (OrderPeriod.CUSTOM, "UTC", None, date(2026, 2, 1)),
        (OrderPeriod.CUSTOM, "UTC", date(2026, 2, 2), date(2026, 2, 1)),
        (OrderPeriod.CUSTOM, "UTC", date(2024, 1, 1), date(2026, 1, 1)),
        (OrderPeriod.RECENT, "UTC", date(2026, 2, 1), None),
    ],
)
def test_invalid_dates_and_timezones_are_rejected(
    period: OrderPeriod, timezone: str, date_from: date | None, date_to: date | None
) -> None:
    with pytest.raises(ValueError):
        resolve_window(period, timezone, date_from, date_to, NOW)


@pytest.mark.parametrize("limit", [0, 51])
def test_order_plan_rejects_out_of_range_limits(limit: int) -> None:
    window = resolve_window(OrderPeriod.RECENT, "UTC", None, None, NOW)
    with pytest.raises(ValueError):
        OrderPlan(window, None, None, limit)
