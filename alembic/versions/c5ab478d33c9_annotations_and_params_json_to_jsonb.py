"""annotations and params json to jsonb

Revision ID: c5ab478d33c9
Revises: a9ea6a914738
Create Date: 2026-09-27 11:48:15.110726

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c5ab478d33c9'
down_revision: Union[str, Sequence[str], None] = 'a9ea6a914738'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


COLUMNS = [("sequences", "annotations"), ("runs", "params")]


def upgrade() -> None:
    """Upgrade schema."""
    for table, column in COLUMNS:
        op.alter_column(table, column, type_=postgresql.JSONB(), postgresql_using=f"{column}::jsonb")


def downgrade() -> None:
    """Downgrade schema."""
    for table, column in COLUMNS:
        op.alter_column(table, column, type_=sa.JSON(), postgresql_using=f"{column}::json")
