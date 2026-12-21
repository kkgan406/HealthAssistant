"""Track version replacement and audit knowledge operations."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("knowledge_documents", sa.Column("superseded_by", sa.Uuid()))
    op.create_table(
        "knowledge_admin_events",
        sa.Column("event_id", sa.Integer(), primary_key=True),
        sa.Column("actor_id", sa.Uuid()),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_documents.document_id"),
            nullable=False,
        ),
        sa.Column(
            "related_document_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_documents.document_id"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_knowledge_admin_events_document_id",
        "knowledge_admin_events",
        ["document_id"],
    )


def downgrade() -> None:
    op.drop_table("knowledge_admin_events")
    op.drop_column("knowledge_documents", "superseded_by")
