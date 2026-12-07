"""runners.holding_until: a runner keeping a failed shard's model for inspection

Revision ID: d2f7a9c4e1b3
Revises: c8e1f4a2d6b9
Create Date: 2026-10-12 21:00:00.000000

`runner run --hold-on-failure 30m`: when a shard fails, its model and GPU stay up until this time
so `protops run shell` can look inside; the runner then tears it down. Null = not holding.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd2f7a9c4e1b3'
down_revision: Union[str, Sequence[str], None] = 'c8e1f4a2d6b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("runners", sa.Column("holding_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("runners", "holding_until")
