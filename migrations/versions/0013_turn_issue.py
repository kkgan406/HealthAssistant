"""Attach a structured issue category to a saved conversation turn."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_turns",
        sa.Column(
            "issue_category",
            sa.String(16),
            sa.CheckConstraint(
                "issue_category IN ('reply', 'citation', 'orders', 'interface')",
                name="ck_turn_issue_category",
            ),
        ),
    )


def downgrade() -> None:
    op.drop_column("conversation_turns", "issue_category")
