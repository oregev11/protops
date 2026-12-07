"""Does this code's database schema match the one it talks to?

Independent labs upgrade at different times, so the CLI, the API and the database can drift apart. The schema is
versioned by alembic: `code_head()` is the newest migration this checkout knows, `db_head(engine)` the one the
database is at. A mismatch is refused with both versions and the fix instead of failing later in some query.

    check_database(engine)                 # the API at startup and the CLI's in-process path: raises SchemaMismatch
    mismatch(api_head, code_head(), theirs_name="the API", ours_name="this CLI")   # -> a message, or None when equal

The API also stamps every answer with `SCHEMA_HEADER` (its code head), which `protops_cli.remote.Remote` compares.
"""

import sys
import time
from functools import lru_cache
from pathlib import Path

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine

from protops_db.migrations import alembic_config

SCHEMA_HEADER = "X-Protops-Schema"


class SchemaMismatch(RuntimeError):
    """The database and this code are at different schema versions; the message names both and the fix.
    `behind`: the database is missing migrations this code has (it may just not be migrated *yet*), not ahead of it."""

    def __init__(self, message: str, behind: bool = False):
        super().__init__(message)
        self.behind = behind


@lru_cache
def _scripts(repo_root: Path | None = None) -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config(repo_root))


def code_head(repo_root: Path | None = None) -> str:
    """The newest alembic revision in this checkout's `alembic/versions`."""
    return _scripts(repo_root).get_current_head()


def db_head(engine: Engine) -> str | None:
    """The revision the database is at; None for a database nothing was ever migrated into."""
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def is_behind(theirs: str | None, ours: str, repo_root: Path | None = None) -> bool:
    """True when `theirs` is an older revision of this code's history (or no schema at all), so migrating fixes it."""
    if theirs is None:
        return True
    try:
        return theirs in {rev.revision for rev in _scripts(repo_root).iterate_revisions(ours, "base")}
    except Exception:   # a revision this code has never heard of: it is newer
        return False


def mismatch(theirs: str | None, ours: str, *, theirs_name: str, ours_name: str, repo_root: Path | None = None) -> str | None:
    """None when both are at the same revision; else a message naming both and which side to bring up to date.

    Example:
        >>> mismatch("a1", "a1", theirs_name="the database", ours_name="this code")
        >>> mismatch(None, "a1", theirs_name="the database", ours_name="this code")
        'the database has no schema yet but this code expects a1: migrate it (scripts/up.sh, or `protops_app.entrypoint migrate`)'
    """
    if theirs == ours:
        return None
    if theirs is None:
        return f"{theirs_name} has no schema yet but {ours_name} expects {ours[:12]}: migrate it (scripts/up.sh, or `protops_app.entrypoint migrate`)"
    head = f"{ours_name} expects schema {ours[:12]}, {theirs_name} is at {theirs[:12]}"
    if is_behind(theirs, ours, repo_root):
        return f"{head}: {theirs_name} is behind. Migrate / upgrade it (docker compose up -d --build, or scripts/cloud/restart_api.sh)"
    return f"{head}: {theirs_name} is ahead. Update {ours_name} to the code that made it (git pull, then `pipenv install --dev`)"


def check_database(engine: Engine, *, ours_name: str = "this code") -> None:
    """Raise `SchemaMismatch` unless the database is at this code's head."""
    theirs = db_head(engine)
    problem = mismatch(theirs, code_head(), theirs_name="the database", ours_name=ours_name)
    if problem:
        raise SchemaMismatch(problem, behind=is_behind(theirs, code_head()))


def wait_for_schema(engine: Engine, *, ours_name: str, timeout_s: float, sleep=time.sleep, clock=time.monotonic) -> None:
    """`check_database`, but a database that is only *behind* gets `timeout_s` to be migrated (`scripts/up.sh` starts the API
    before it runs `migrate`). A database that is ahead, or still behind at the deadline, raises at once."""
    deadline = clock() + timeout_s
    while True:
        try:
            return check_database(engine, ours_name=ours_name)
        except SchemaMismatch as exc:
            if not exc.behind or clock() >= deadline:
                raise
            print(f"waiting for the database to be migrated: {exc}", file=sys.stderr)
            sleep(2)
