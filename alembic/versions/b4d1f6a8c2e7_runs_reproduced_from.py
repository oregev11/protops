"""runs.reproduced_from

Revision ID: b4d1f6a8c2e7
Revises: a7d3e9b1c4f2
Create Date: 2026-11-01 12:00:00.000000

A reproduced run points at the run it copies in a column of its own, so `SELECT ... WHERE reproduced_from IS NOT NULL`
finds them (before: only `request->>'reproduced_from'`, a handle inside a JSON blob). Runs reproduced before this
migration are filled in from that handle.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b4d1f6a8c2e7'
down_revision: Union[str, Sequence[str], None] = 'a7d3e9b1c4f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("reproduced_from", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_runs_reproduced_from", "runs", "runs", ["reproduced_from"], ["id"])
    op.execute("UPDATE runs copy SET reproduced_from = source.id FROM runs source "
               "WHERE source.hid = copy.request->>'reproduced_from'")


def downgrade() -> None:
    op.drop_constraint("fk_runs_reproduced_from", "runs", type_="foreignkey")
    op.drop_column("runs", "reproduced_from")
