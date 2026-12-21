"""Attach a single optional rating to each saved conversation turn."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_turns",
        sa.Column(
            "rating",
            sa.String(16),
            sa.CheckConstraint(
                "rating IN ('helpful', 'not_helpful')", name="ck_turn_rating"
            ),
        ),
    )


def downgrade() -> None:
    op.drop_column("conversation_turns", "rating")
