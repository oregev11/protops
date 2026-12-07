"""local storage_uri values become keys, not absolute paths

Revision ID: d8b3c40f5e21
Revises: c2f70b9e14a8
Create Date: 2026-10-05 17:30:00.000000

`LocalStorage.put` used to return the writing process's own absolute path, so a file written
by the API container (`/data/protops-storage/...`) was unreadable from the CLI (`./data/storage`)
and vice versa. It now returns the key, which both resolve against their own root.

Existing rows hold the old absolute paths. `LocalStorage` still reads an absolute key, so
nothing breaks without this — but a row written by the container stays unreadable from the
host until it is rewritten, which is the whole point of the change.

Only local paths are touched: an `s3://bucket/key` URI is already root-independent.

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'd8b3c40f5e21'
down_revision: Union[str, Sequence[str], None] = 'c2f70b9e14a8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (table, column, the key prefix `protops_storage` writes under)
URI_COLUMNS = (
    ("structures", "storage_uri", "structures"),
    ("runs", "log_uri", "runs"),
    ("runs", "report_uri", "runs"),
)


def upgrade() -> None:
    """Upgrade schema."""
    for table, column, prefix in URI_COLUMNS:
        # '/var/…/data/storage/structures/STR-1.pdb' -> 'structures/STR-1.pdb'
        op.execute(
            f"""
            UPDATE {table}
               SET {column} = regexp_replace({column}, '^.*/({prefix}/)', '\\1')
             WHERE {column} LIKE '/%' AND {column} LIKE '%/{prefix}/%'
            """
        )


def downgrade() -> None:
    """Downgrade schema.

    A key cannot be turned back into an absolute path without knowing the root that wrote it,
    and that root is config, not data. Old code reads an absolute path only, so a downgrade
    leaves these rows unreadable by it — the files themselves are untouched, and re-upgrading
    makes them readable again.
    """
