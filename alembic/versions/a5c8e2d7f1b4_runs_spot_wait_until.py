"""runs.spot_wait_until: a --spot start that may wait for capacity until this time

Revision ID: a5c8e2d7f1b4
Revises: b4d1f6a8c2e7
Create Date: 2026-11-01 19:00:00.000000

`runner start --spot --spot-wait 12h`: the API cancels the SkyPilot job if no runner registered by then, so a closed
terminal can never leave a wait (and SkyPilot's jobs controller VM) billing for ever. Cleared when a runner registers.
Null = not waiting.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a5c8e2d7f1b4'
down_revision: Union[str, Sequence[str], None] = 'b4d1f6a8c2e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("runs", sa.Column("spot_wait_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("runs", "spot_wait_until")
