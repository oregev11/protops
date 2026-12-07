"""runs.build_record and runners.image

Revision ID: c5e8a1d7f2b9
Revises: d2f7a9c4e1b3
Create Date: 2026-10-21 09:40:00.826131

What `protops run reproduce` needs to know: the commit a run's model image was built from (`runs.build_record`, read
from the image's OCI label at submit) and the image each runner started from (`runners.image`). Both nullable: runs
and runners from before carry nothing.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c5e8a1d7f2b9'
down_revision: Union[str, Sequence[str], None] = 'd2f7a9c4e1b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("build_record", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("runners", sa.Column("image", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("runners", "image")
    op.drop_column("runs", "build_record")
