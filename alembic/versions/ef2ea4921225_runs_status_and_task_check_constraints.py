"""runs status and task check constraints

Revision ID: ef2ea4921225
Revises: cd37c20322dc
Create Date: 2026-09-27 14:31:37.596098

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ef2ea4921225'
down_revision: Union[str, Sequence[str], None] = 'cd37c20322dc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Restrict RUN.status / RUN.task to the values the code allows.
# Literal copies, not imports from protops_db.models: a migration must keep
# describing this revision even if the model changes later.
STATUSES = ("queued", "running", "cancelling", "succeeded", "failed", "cancelled")
TASKS = ("generate", "score")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_check_constraint("ck_runs_status", "runs", _in("status", STATUSES))
    op.create_check_constraint("ck_runs_task", "runs", _in("task", TASKS))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("ck_runs_task", "runs", type_="check")
    op.drop_constraint("ck_runs_status", "runs", type_="check")
