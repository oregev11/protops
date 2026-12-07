"""runs.model_image_pinned

Revision ID: a7d3e9b1c4f2
Revises: c5e8a1d7f2b9
Create Date: 2026-10-26 15:00:00.000000

A short model name or tag is expanded at submit and pinned to a digest when the run starts, so a run needs to say
whether `model_image` is already that final pinned reference. Runs from before pinned it at submit: they are backfilled
as pinned, or their next start would resolve their image again.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7d3e9b1c4f2'
down_revision: Union[str, Sequence[str], None] = 'c5e8a1d7f2b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("model_image_pinned", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.execute("UPDATE runs SET model_image_pinned = true WHERE model_image IS NOT NULL")


def downgrade() -> None:
    op.drop_column("runs", "model_image_pinned")
