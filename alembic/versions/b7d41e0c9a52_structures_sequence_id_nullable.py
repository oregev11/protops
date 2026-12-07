"""structures.sequence_id nullable

Revision ID: b7d41e0c9a52
Revises: ef2ea4921225
Create Date: 2026-09-28 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7d41e0c9a52'
down_revision: Union[str, Sequence[str], None] = 'ef2ea4921225'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# An imported structure isn't linked to a sequence: protops doesn't derive a
# sequence from a structure (review). The link is set only when
# the user pairs a structure with a sequence, or a model generates it for one.


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column("structures", "sequence_id", existing_type=sa.UUID(), nullable=True)


def downgrade() -> None:
    """Downgrade schema. Unlinked structure rows are deleted (their stored files are not)."""
    op.execute("DELETE FROM structures WHERE sequence_id IS NULL")
    op.alter_column("structures", "sequence_id", existing_type=sa.UUID(), nullable=False)
