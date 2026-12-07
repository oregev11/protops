"""run_items, scores.structure_id, structures.content_hash (schema), runs.git_sha

Revision ID: f3a8d2c61b07
Revises: e7c3b91d5a20
Create Date: 2026-10-01 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f3a8d2c61b07'
down_revision: Union[str, Sequence[str], None] = 'e7c3b91d5a20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# A SCORE or RUN_ITEM points at a sequence, a structure, or both, never neither.
# Literal, not imported from protops_db: a migration describes its own revision.
SEQUENCE_OR_STRUCTURE = "sequence_id IS NOT NULL OR structure_id IS NOT NULL"


def upgrade() -> None:
    """Upgrade schema."""
    # The run's input manifest: one row per item the model received.
    op.create_table(
        "run_items",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("runs.id"), primary_key=True),
        sa.Column("item_id", sa.String(), primary_key=True),
        sa.Column("sequence_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sequences.id"), nullable=True),
        sa.Column("structure_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("structures.id"), nullable=True),
        sa.CheckConstraint(SEQUENCE_OR_STRUCTURE, name="ck_run_items_sequence_or_structure"),
    )

    # A score records what was scored and against which structure.
    op.add_column(
        "scores",
        sa.Column("structure_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("structures.id"), nullable=True),
    )
    op.alter_column("scores", "sequence_id", nullable=True)
    op.create_check_constraint("ck_scores_sequence_or_structure", "scores", SEQUENCE_OR_STRUCTURE)

    # File fingerprint for exact-content dedup. Existing rows stay null: the
    # migration doesn't read protops-storage, so the index is unique only where set.
    op.add_column("structures", sa.Column("content_hash", sa.String(), nullable=True))
    op.create_index(
        "uq_structures_content_hash", "structures", ["content_hash"], unique=True,
        postgresql_where=sa.text("content_hash IS NOT NULL"),
    )

    # The protops commit that submitted each run, for reproducibility. Null on older runs.
    op.add_column("runs", sa.Column("git_sha", sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("runs", "git_sha")
    op.drop_index("uq_structures_content_hash", table_name="structures")
    op.drop_column("structures", "content_hash")

    # A structure-only score has no place in the old schema, so it goes.
    op.execute("DELETE FROM scores WHERE sequence_id IS NULL")
    op.drop_constraint("ck_scores_sequence_or_structure", "scores", type_="check")
    op.alter_column("scores", "sequence_id", nullable=False)
    op.drop_column("scores", "structure_id")

    op.drop_table("run_items")
