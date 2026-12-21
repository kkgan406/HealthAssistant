from base64 import b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, StringConstraints

ORDER_LOOKBACK = timedelta(days=90)
MAX_CUSTOM_DAYS = 366
MAX_ORDER_ITEMS = 50


class OrderPeriod(StrEnum):
    RECENT = "recent"
    LAST_MONTH = "last_month"
    CUSTOM = "custom"


class OrderStatus(StrEnum):
    COMPLETED = "completed"
    PENDING = "pending"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class OrderFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: OrderPeriod = OrderPeriod.RECENT
    date_from: date | None = None
    date_to: date | None = None
    product: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
        ]
        | None
    ) = None
    status: OrderStatus | None = None


@dataclass(frozen=True)
class OrderWindow:
    start: datetime
    end: datetime


@dataclass(frozen=True)
class OrderPosition:
    purchased_at: datetime
    order_id: UUID
    item_id: UUID


@dataclass(frozen=True)
class OrderPlan:
    window: OrderWindow
    product: str | None
    status: OrderStatus | None
    limit: int
    after: OrderPosition | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= MAX_ORDER_ITEMS:
            raise ValueError("Order page size is out of range")


def order_timezone(timezone: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Invalid order timezone") from None


def resolve_window(
    period: OrderPeriod,
    timezone: str,
    date_from: date | None,
    date_to: date | None,
    now: datetime,
) -> OrderWindow:
    zone = order_timezone(timezone)
    if period is OrderPeriod.CUSTOM:
        if (
            date_from is None
            or date_to is None
            or not 0 <= (date_to - date_from).days < MAX_CUSTOM_DAYS
        ):
            raise ValueError("Invalid custom order dates")
        start = date_from
        end = date_to
    else:
        if date_from is not None or date_to is not None:
            raise ValueError("Explicit dates require the custom period")
        if period is OrderPeriod.RECENT:
            end_utc = now.astimezone(UTC)
            return OrderWindow(end_utc - ORDER_LOOKBACK, end_utc)
        first_of_month = now.astimezone(zone).date().replace(day=1)
        end = first_of_month - timedelta(days=1)
        start = end.replace(day=1)
    try:
        start_utc = datetime.combine(start, time.min, zone).astimezone(UTC)
        end_utc = datetime.combine(end + timedelta(days=1), time.min, zone).astimezone(
            UTC
        )
    except OverflowError:
        raise ValueError("Unrepresentable order dates") from None
    return OrderWindow(start_utc, end_utc)


def encode_cursor(position: OrderPosition, scope: str) -> str:
    payload = "|".join(
        (
            scope,
            position.purchased_at.isoformat(),
            position.order_id.hex,
            position.item_id.hex,
        )
    )
    return urlsafe_b64encode(payload.encode("ascii")).decode("ascii")


def decode_cursor(cursor: str, scope: str, window: OrderWindow) -> OrderPosition:
    try:
        raw = b64decode(cursor, altchars=b"-_", validate=True).decode("ascii")
        key, timestamp, order_id, item_id = raw.split("|")
        purchased_at = datetime.fromisoformat(timestamp)
        if (
            key != scope
            or purchased_at.tzinfo is None
            or not window.start <= purchased_at < window.end
        ):
            raise ValueError
        return OrderPosition(
            purchased_at.astimezone(UTC), UUID(order_id), UUID(item_id)
        )
    except (ValueError, OverflowError):
        raise ValueError("Invalid order cursor") from None
