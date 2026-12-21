from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from sqlite3 import Connection as SQLiteConnection
from uuid import UUID

from sqlalchemy import (
    Column,
    Connection,
    DateTime,
    Engine,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
    Uuid,
    and_,
    create_engine,
    event,
    or_,
    select,
)

from healthassist.consent import ConsentState
from healthassist.orders_query import OrderPlan, OrderPosition

metadata = MetaData()
products = Table(
    "products",
    metadata,
    Column("product_id", Uuid, primary_key=True),
    Column("name", String(120), nullable=False),
    Column("specification", String(120), nullable=False),
)
orders = Table(
    "orders",
    metadata,
    Column("order_id", Uuid, primary_key=True),
    Column("user_id", Uuid, nullable=False),
    Column("status", String(32), nullable=False),
    Column("purchased_at", DateTime(timezone=True), nullable=False),
)
Index("ix_orders_user_purchased_at", orders.c.user_id, orders.c.purchased_at)
order_items = Table(
    "order_items",
    metadata,
    Column("item_id", Uuid, primary_key=True),
    Column("order_id", Uuid, ForeignKey("orders.order_id"), nullable=False, index=True),
    Column("product_id", Uuid, ForeignKey("products.product_id"), nullable=False),
)


@dataclass(frozen=True)
class PurchaseItem:
    order_id: UUID
    purchased_at: datetime
    status: str
    product_name: str
    specification: str


@dataclass(frozen=True)
class OrderPage:
    items: list[PurchaseItem]
    next_position: OrderPosition | None


class OrderAccessDenied(Exception):
    pass


@contextmanager
def order_consent(
    read_consent: Callable[[], ConsentState],
) -> Iterator[Callable[[], None]]:
    initial = read_consent()
    if not initial.granted:
        raise OrderAccessDenied

    def check_current_version() -> None:
        if read_consent() != initial:
            raise OrderAccessDenied

    yield check_current_version
    check_current_version()


def create_order_engine(url: str) -> Engine:
    engine = create_engine(url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", sqlite_read_only)
    elif engine.dialect.name == "postgresql":
        event.listen(engine, "begin", postgres_read_only)
    return engine


def sqlite_read_only(connection: SQLiteConnection, _record: object) -> None:
    cursor = connection.execute("PRAGMA query_only = ON")
    cursor.close()


def postgres_read_only(connection: Connection) -> None:
    connection.exec_driver_sql("SET TRANSACTION READ ONLY")
    connection.exec_driver_sql("SET LOCAL statement_timeout = 1500")


def read_order_page(engine: Engine, user_id: UUID, plan: OrderPlan) -> OrderPage:
    order_id = orders.c.order_id
    purchased_at = orders.c.purchased_at
    item_id = order_items.c.item_id
    query = (
        select(
            item_id,
            order_id,
            purchased_at,
            orders.c.status,
            products.c.name,
            products.c.specification,
        )
        .select_from(
            orders.join(order_items, orders.c.order_id == order_items.c.order_id).join(
                products, order_items.c.product_id == products.c.product_id
            )
        )
        .where(
            orders.c.user_id == user_id,
            purchased_at >= plan.window.start,
            purchased_at < plan.window.end,
        )
        .order_by(purchased_at.desc(), order_id, item_id)
        .limit(plan.limit + 1)
    )
    if plan.product is not None:
        query = query.where(products.c.name.icontains(plan.product, autoescape=True))
    if plan.status is not None:
        query = query.where(orders.c.status == plan.status.value)
    if (after := plan.after) is not None:
        query = query.where(
            or_(
                purchased_at < after.purchased_at,
                and_(purchased_at == after.purchased_at, order_id > after.order_id),
                and_(
                    purchased_at == after.purchased_at,
                    order_id == after.order_id,
                    item_id > after.item_id,
                ),
            )
        )
    with engine.connect() as connection:
        records = connection.execute(query).all()
    items = [
        PurchaseItem(
            order_id=record_order_id,
            purchased_at=timestamp.astimezone(UTC)
            if timestamp.tzinfo
            else timestamp.replace(tzinfo=UTC),
            status=status,
            product_name=name,
            specification=specification,
        )
        for _, record_order_id, timestamp, status, name, specification in records[
            : plan.limit
        ]
    ]
    position = None
    if len(records) > plan.limit:
        last = items[-1]
        position = OrderPosition(
            last.purchased_at, last.order_id, records[plan.limit - 1][0]
        )
    return OrderPage(items, position)
