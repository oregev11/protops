"""runs.cleared_at: a finished run hidden from the Workloads page

Revision ID: c7e1a9d4b2f6
Revises: a5c8e2d7f1b4
Create Date: 2026-11-22 12:00:00.000000

The Workloads page's "Clear" buttons set it. Only the page's table skips the run; its data, the CLI and its own page are
unchanged. Null = shown.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7e1a9d4b2f6'
down_revision: Union[str, Sequence[str], None] = 'a5c8e2d7f1b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("runs", sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("runs", "cleared_at")
