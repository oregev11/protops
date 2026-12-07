"""run_shards.model_log_uri: each shard's model container output, kept in storage

Revision ID: a7d3e5c1f9b2
Revises: f4c2a7e9b1d3
Create Date: 2026-10-08 20:00:00.000000

A model that fails explains itself in its own stdout/stderr (a traceback, CUDA out of memory).
The runner streams it into storage per shard, so it survives the container and the
machine; `protops run logs` reads it from here, next to the runner's own log (`runs.log_uri`).

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7d3e5c1f9b2'
down_revision: Union[str, Sequence[str], None] = 'f4c2a7e9b1d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("run_shards", sa.Column("model_log_uri", sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("run_shards", "model_log_uri")
