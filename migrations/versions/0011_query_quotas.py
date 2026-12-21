"""Store fixed-window query quotas shared between PostgreSQL workers."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "query_quotas",
        sa.Column("bucket", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("subject_key", sa.LargeBinary(32), primary_key=True),
        sa.Column("consumed", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("query_quotas")
