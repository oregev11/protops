"""drop runs.result_cursor: a run's cursors live on its shards

Revision ID: f4c2a7e9b1d3
Revises: b7d2e5f1c3a8
Create Date: 2026-10-08 18:00:00.000000

The orchestrator now drives a shard and resumes from `run_shards.result_cursor`; the
run-level cursor is no longer read or written. Its value was copied into each run's backfilled
shard by e1b6c4a9d7f2, so nothing is lost. Downgrade restores it from the run's first shard.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f4c2a7e9b1d3'
down_revision: Union[str, Sequence[str], None] = 'b7d2e5f1c3a8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_column("runs", "result_cursor")


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column("runs", sa.Column("result_cursor", sa.String(), nullable=True))
    op.execute("""
        UPDATE runs r SET result_cursor = s.result_cursor
          FROM (SELECT DISTINCT ON (run_id) run_id, result_cursor FROM run_shards ORDER BY run_id, handle) s
         WHERE s.run_id = r.id
    """)
