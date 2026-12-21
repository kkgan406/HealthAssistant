from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Connection,
    DateTime,
    Engine,
    Integer,
    MetaData,
    Table,
    Uuid,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.exc import SQLAlchemyError

metadata = MetaData()
model_control = Table(
    "model_control",
    metadata,
    Column("control_id", Integer, primary_key=True, autoincrement=False),
    Column("enabled", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
    CheckConstraint("control_id = 1", name="ck_model_control_singleton"),
)
model_control_events = Table(
    "model_control_events",
    metadata,
    Column("version", Integer, primary_key=True, autoincrement=False),
    Column("enabled", Boolean, nullable=False),
    Column("actor_id", Uuid, nullable=False),
    Column(
        "created_at", DateTime(timezone=True), server_default=func.now(), nullable=False
    ),
)


class ModelDisabled(Exception):
    pass


class ModelControlConflict(Exception):
    pass


@dataclass(frozen=True)
class ModelControlState:
    enabled: bool
    version: int

    def allows(self, admitted_version: int) -> bool:
        return self.enabled and self.version == admitted_version


def _read_state(connection: Connection) -> ModelControlState:
    control = model_control.c
    row = connection.execute(
        select(control.enabled, control.version).where(control.control_id == 1)
    ).one()
    return ModelControlState(*row)


class ModelControl:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def state(self) -> ModelControlState:
        with self._engine.connect() as connection:
            return _read_state(connection)

    def _model_state(self) -> ModelControlState:
        try:
            return self.state()
        except SQLAlchemyError:
            raise ModelDisabled from None

    def admit(self) -> Callable[[], None]:
        state = self._model_state()
        if not state.enabled:
            raise ModelDisabled

        def check_revision() -> None:
            if not self._model_state().allows(state.version):
                raise ModelDisabled

        return check_revision

    def change(
        self, enabled: bool, expected_version: int, actor_id: UUID
    ) -> ModelControlState:
        control = model_control.c
        with self._engine.begin() as connection:
            version = connection.execute(
                update(model_control)
                .where(
                    control.control_id == 1,
                    control.version == expected_version,
                    control.enabled != enabled,
                )
                .values(enabled=enabled, version=control.version + 1)
                .returning(control.version)
            ).scalar_one_or_none()
            if version is not None:
                connection.execute(
                    insert(model_control_events).values(
                        actor_id=actor_id,
                        enabled=enabled,
                        version=version,
                    )
                )
                return ModelControlState(enabled, version)
            state = _read_state(connection)
            if state.enabled == enabled and state.version - expected_version in (0, 1):
                return state
            raise ModelControlConflict
