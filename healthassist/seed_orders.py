from datetime import UTC, datetime, timedelta
from os import environ
from uuid import UUID

from sqlalchemy import Engine, create_engine
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from healthassist.orders import order_items, orders, products

DEMO_PURCHASES = (
    (1, 101, 501, 901, 1, "合成商品 A"),
    (2, 102, 502, 902, 2, "合成商品 B"),
    (1, 103, 503, 903, 91, "合成历史商品"),
)


def seed_demo_orders(engine: Engine, now: datetime) -> None:
    insert = sqlite_insert if engine.dialect.name == "sqlite" else postgres_insert
    with engine.begin() as connection:
        for user_id, order_id, product_id, item_id, days_ago, name in DEMO_PURCHASES:
            connection.execute(
                insert(products)
                .values(
                    product_id=UUID(int=product_id), name=name, specification="演示规格"
                )
                .on_conflict_do_nothing()
            )
            connection.execute(
                insert(orders)
                .values(
                    order_id=UUID(int=order_id),
                    user_id=UUID(int=user_id),
                    purchased_at=now - timedelta(days=days_ago),
                    status="completed",
                )
                .on_conflict_do_nothing()
            )
            connection.execute(
                insert(order_items)
                .values(
                    item_id=UUID(int=item_id),
                    order_id=UUID(int=order_id),
                    product_id=UUID(int=product_id),
                )
                .on_conflict_do_nothing()
            )


def main() -> None:
    engine = create_engine(environ["HEALTHASSIST_DATABASE_URL"])
    try:
        seed_demo_orders(engine, datetime.now(UTC))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
