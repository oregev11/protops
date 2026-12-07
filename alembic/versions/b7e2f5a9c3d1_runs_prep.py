"""runs.prep: the bleaching a run's inputs got

Revision ID: b7e2f5a9c3d1
Revises: a1c4e9d2b6f3
Create Date: 2026-10-01 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b7e2f5a9c3d1'
down_revision: Union[str, Sequence[str], None] = 'a1c4e9d2b6f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # {"recipe": [...the effective recipe...], "notes": {"STR-31": [...]}, "skipped": [...]}; null on older runs.
    op.add_column("runs", sa.Column("prep", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("runs", "prep")
