from os import environ

from sqlalchemy import create_engine


def main() -> None:
    engine = create_engine(environ["HEALTHASSIST_DATABASE_URL"])
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO healthassist_app"
            )
            connection.exec_driver_sql(
                "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO healthassist_app"
            )
            connection.exec_driver_sql(
                "REVOKE ALL ON products, orders, order_items, alembic_version FROM healthassist_app"
            )
            connection.exec_driver_sql(
                "GRANT SELECT ON products, orders, order_items TO healthassist_order_reader"
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
