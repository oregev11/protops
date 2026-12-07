"""readable hid columns (SEQ-n / STR-n / RUN-n as text)

Revision ID: e7c3b91d5a20
Revises: d4f1a8c2e7b3
Create Date: 2026-09-30 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e7c3b91d5a20'
down_revision: Union[str, Sequence[str], None] = 'd4f1a8c2e7b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Each handle table gets `hid`, the handle as people write it ('SEQ-142'), so browsing the
# DB (psql, the SQL console, table exports) shows the human id, not a bare integer.
# It's GENERATED from `handle`, so it can never drift from it.
# Literal prefixes, not imports from protops_db: a migration describes its own revision.
PREFIXES = {"sequences": "SEQ", "structures": "STR", "runs": "RUN"}


def upgrade() -> None:
    """Upgrade schema."""
    for table, prefix in PREFIXES.items():
        op.add_column(table, sa.Column("hid", sa.String(), sa.Computed(f"'{prefix}-' || handle", persisted=True),
                                       nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    for table in PREFIXES:
        op.drop_column(table, "hid")
