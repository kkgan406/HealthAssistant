from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Column,
    Connection,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Uuid,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert


class ConsentScope(StrEnum):
    ORDER_PERSONALIZATION = "order_personalization"
    LONG_TERM_PROFILE = "long_term_profile"


metadata = MetaData()
consents = Table(
    "consents",
    metadata,
    Column("user_id", Uuid, primary_key=True),
    Column("scope", String(32), primary_key=True),
    Column("granted", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
)
consent_events = Table(
    "consent_events",
    metadata,
    Column("user_id", Uuid, primary_key=True),
    Column("scope", String(32), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("granted", Boolean, nullable=False),
    Column(
        "created_at", DateTime(timezone=True), server_default=func.now(), nullable=False
    ),
)

conflict_inserts = {"postgresql": postgres_insert, "sqlite": sqlite_insert}


class ConsentVersionConflict(Exception):
    pass


@dataclass(frozen=True)
class ConsentState:
    granted: bool = False
    version: int = 0

    def accepts_unchanged(self, granted: bool, expected_version: int) -> bool:
        return self.granted == granted and self.version - expected_version in (0, 1)


def read_consent(
    connection: Connection, user_id: UUID, scope: ConsentScope
) -> ConsentState:
    row = connection.execute(
        select(consents.c.granted, consents.c.version).where(
            consents.c.user_id == user_id, consents.c.scope == scope.value
        )
    ).one_or_none()
    return ConsentState(*row) if row is not None else ConsentState()


def lock_consent(
    connection: Connection, user_id: UUID, scope: ConsentScope
) -> ConsentState:
    owner = (consents.c.user_id == user_id, consents.c.scope == scope.value)
    if connection.dialect.name == "sqlite":
        # Acquire the SQLite writer lock before reading consent and profile revisions.
        statement = (
            update(consents)
            .where(*owner)
            .values(version=consents.c.version)
            .returning(consents.c.granted, consents.c.version)
        )
    else:
        statement = (
            select(consents.c.granted, consents.c.version)
            .where(*owner)
            .with_for_update()
        )
    row = connection.execute(statement).one_or_none()
    return ConsentState(*row) if row is not None else ConsentState()


def change_consent(
    connection: Connection,
    user_id: UUID,
    scope: ConsentScope,
    granted: bool,
    expected_version: int,
) -> ConsentState:
    next_version = expected_version + 1
    if expected_version > 0:
        statement = (
            update(consents)
            .where(
                consents.c.user_id == user_id,
                consents.c.scope == scope.value,
                consents.c.version == expected_version,
                consents.c.granted != granted,
            )
            .values(granted=granted, version=next_version)
            .returning(consents.c.version)
        )
        new_version = connection.execute(statement).scalar_one_or_none()
    elif granted:
        insert_current = conflict_inserts[connection.dialect.name]
        first_grant = (
            insert_current(consents)
            .values(user_id=user_id, scope=scope.value, granted=True, version=1)
            .on_conflict_do_nothing(
                index_elements=[consents.c.user_id, consents.c.scope]
            )
            .returning(consents.c.version)
        )
        new_version = connection.execute(first_grant).scalar_one_or_none()
    else:
        new_version = None

    if new_version is not None:
        connection.execute(
            insert(consent_events).values(
                user_id=user_id, scope=scope.value, version=new_version, granted=granted
            )
        )
        return ConsentState(granted, new_version)

    state = read_consent(connection, user_id, scope)
    if state.accepts_unchanged(granted, expected_version):
        return state
    raise ConsentVersionConflict
