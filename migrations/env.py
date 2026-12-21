from os import environ

from alembic import context
from sqlalchemy import create_engine, pool

from healthassist.consent import metadata as consent_metadata
from healthassist.knowledge_semantic import metadata as knowledge_metadata
from healthassist.messages import metadata as conversation_metadata
from healthassist.model_control import metadata as model_control_metadata
from healthassist.orders import metadata as order_metadata
from healthassist.profiles import metadata as profile_metadata
from healthassist.query_limits import metadata as query_quota_metadata

config = context.config
metadata = [
    conversation_metadata,
    consent_metadata,
    order_metadata,
    knowledge_metadata,
    profile_metadata,
    model_control_metadata,
    query_quota_metadata,
]


def migrate() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection, target_metadata=metadata)
        with context.begin_transaction():
            context.run_migrations()
        return

    database_url = environ["HEALTHASSIST_DATABASE_URL"]
    if context.is_offline_mode():
        context.configure(
            url=database_url, literal_binds=True, target_metadata=metadata
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(database_url, poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


migrate()
