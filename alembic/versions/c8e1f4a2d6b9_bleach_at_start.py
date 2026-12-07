"""runs.model_pin + run_shards.prep: bleaching runs when a shard starts

Revision ID: c8e1f4a2d6b9
Revises: a7d3e5c1f9b2
Create Date: 2026-10-12 18:00:00.000000

`submit` no longer bleaches (it can't see an image's recipe without starting it). Each shard
bleaches its own items in `start_job`, from its model's /metadata, and records what it did in
`run_shards.prep`. A --model-endpoint run is pinned by its /metadata at submit (`runs.model_pin`);
an image run by its digest, in `runs.model_image` (no new column).

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c8e1f4a2d6b9'
down_revision: Union[str, Sequence[str], None] = 'a7d3e5c1f9b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("runs", sa.Column("model_pin", postgresql.JSONB(), nullable=True))
    op.add_column("run_shards", sa.Column("prep", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("run_shards", "prep")
    op.drop_column("runs", "model_pin")
