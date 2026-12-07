"""runs.task follows the task registry: drop the ck_runs_task CHECK (contract v2)

Revision ID: a1c4e9d2b6f3
Revises: f3a8d2c61b07
Create Date: 2026-10-01 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'a1c4e9d2b6f3'
down_revision: Union[str, Sequence[str], None] = 'f3a8d2c61b07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Tasks are a platform registry now (protops_core.tasks), so new
# ones (fold, embed, ...) don't need a migration. create_run() checks a run's task
# against the registry instead. The downgrade restores the old closed list.
OLD_TASKS = "task IN ('generate', 'score')"


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint("ck_runs_task", "runs", type_="check")


def downgrade() -> None:
    """Downgrade schema."""
    op.create_check_constraint("ck_runs_task", "runs", OLD_TASKS)
