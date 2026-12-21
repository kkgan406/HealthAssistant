"""Add encrypted turn-boundary dialogue state."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_turns", sa.Column("dialogue_checkpoint", sa.LargeBinary())
    )


def downgrade() -> None:
    op.drop_column("conversation_turns", "dialogue_checkpoint")
