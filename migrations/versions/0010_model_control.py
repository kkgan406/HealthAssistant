"""Persist the live external model control and its audit history."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    control = op.create_table(
        "model_control",
        sa.Column("control_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("control_id = 1", name="ck_model_control_singleton"),
    )
    op.bulk_insert(control, [{"control_id": 1, "enabled": True, "version": 0}])
    op.create_table(
        "model_control_events",
        sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("model_control_events")
    op.drop_table("model_control")
