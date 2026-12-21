"""Persist model-specific knowledge embeddings."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "knowledge_embeddings",
        sa.Column(
            "chunk_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_chunks.chunk_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("model_id", sa.String(120), primary_key=True),
        sa.Column(
            "embedding", Vector(384).with_variant(sa.JSON(), "sqlite"), nullable=False
        ),
    )
    op.create_index(
        "ix_knowledge_embeddings_model_id", "knowledge_embeddings", ["model_id"]
    )


def downgrade() -> None:
    op.drop_table("knowledge_embeddings")
