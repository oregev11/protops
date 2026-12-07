"""Shared pytest fixtures for the tests that need a real Postgres.

`_test_database` **provisions a disposable database of its own** for every test session and points
`DATABASE_URL` at it. `db_engine` then runs `alembic upgrade head` once per session against it, and
`db_session` wraps each individual test in a transaction rolled back at teardown, so tests never
leak writes into each other without re-running migrations per test. Never SQLite: schema behavior is
Postgres-specific.

-------------------------------------------------------------------------------------------------
Why the suite creates its own database, and never uses the one it is handed
-------------------------------------------------------------------------------------------------
This suite is destructive by design: `tests/protops_db/test_migrations.py`'s `clean_schema` runs
`alembic downgrade base` -- dropping every table -- as the first act of each of its tests. Aimed at
a live database that is a data-loss event, and a developer's exported `DATABASE_URL` is usually
aimed at exactly that.

So the database name in `DATABASE_URL` is **deliberately ignored**. It is read only for *cluster
coordinates* -- host, port, user, password. Every session creates `protops_test_<timestamp>_<id>`,
migrates it, runs in it, and drops it at the end. The protection is structural rather than advisory:
with `DATABASE_URL` pointed straight at a production database, the suite still cannot read or write
it, because the only database it ever opens is one whose name it generated.

The maintenance connection used to issue `CREATE DATABASE` connects to `postgres`, not to the given
name, so the given database is never opened at all.

`DATABASE_URL` is the **one and only** channel for the provisioned URL, and that is load-bearing:
`alembic/env.py` calls `config.set_main_option("sqlalchemy.url", get_database_url())` on every
`command.upgrade`/`downgrade`, unconditionally overwriting whatever the caller set. Passing the
provisioned URL as an argument while leaving `os.environ` alone would split the session in two --
the tests' engine on the provisioned database, alembic still on the original `DATABASE_URL` -- and
alembic is the destructive half. `tests/test_provisioning.py` holds a sentinel-row test that proves
a real database survives a full run.

Where the cluster comes from, first match wins:

``PROTOPS_TEST_POSTGRES_URL``  a cluster to create the test database on.
``DATABASE_URL``               its host/port/user/password only; its database name is ignored.
(default)                      the throwaway container CONTRIBUTING.md documents on port 5599.

``PROTOPS_TEST_DATABASE_URL`` is the one escape hatch, for a cluster that forbids
`CREATE DATABASE` (managed Postgres). It is used **exactly as given, and that database WILL BE
WIPED** -- `test_migrations.py` downgrades it to base. Nothing else opens a database the suite did
not create.
"""

import os
import time
import uuid

import pytest
from alembic import command
from sqlalchemy import create_engine, make_url, text

from protops_db.database import make_engine, make_session_factory
from protops_db.migrations import alembic_config


# What a developer's terminal may export for the real API they work against (`protops login`, a hub's env file). The tests
# build their own apps and runners, so these must not leak in: an API key turns every unauthenticated test request into a 401.
TERMINAL_SETTINGS = ("PROTOPS_API_KEY", "PROTOPS_API_URL", "PROTOPS_REGISTRY")

#: Every database this suite creates is named with this prefix, so a leaked one is recognisable and
#: the sweep below can reclaim it. `tests/test_provisioning.py` asserts the running database matches.
PROVISIONED_PREFIX = "protops_test_"
#: The throwaway container CONTRIBUTING.md documents. Deliberately *not* the local stack's 5544:
#: that cluster holds real run records, and this suite issues CREATE/DROP DATABASE and CREATE ROLE.
DEFAULT_CLUSTER_URL = "postgresql+psycopg2://postgres:postgres@localhost:5599/postgres"
#: A provisioned database older than this was orphaned by a SIGKILL or a power cut; reclaim it.
SWEEP_AFTER_SECONDS = 24 * 60 * 60


def pytest_configure(config):
    """Runs before collection, so module-level apps and clients see a clean environment too."""
    for name in TERMINAL_SETTINGS:
        os.environ.pop(name, None)


#: Requesting any of these means the test cannot run without Postgres.
DATABASE_FIXTURES = frozenset({"_test_database", "db_engine", "db_session"})


def pytest_collection_modifyitems(config, items):
    """Mark every test that needs the database as `integration`, whether or not its file says so.

    The `integration` marker is what `-m "not integration"` (the pre-commit hook) filters on, so a
    test that needs Postgres but forgets the marker lands in the *fast* suite and skips silently.
    That is not hypothetical: until the database tier was fixed the fast suite silently skipped 39 such tests in
    `tests/protops_runner/test_runner.py`, `test_parallel.py` and
    `tests/integration/workloads/test_stage2.py` -- the last because `pytestmark` was set in that
    directory's **conftest**, where it has no effect on other modules.

    Deriving the marker from the fixtures a test requests removes the chance to forget it: the
    fixture is the real dependency, and it cannot be omitted the way a marker can. Tests that need
    no database -- including the pure ones living in the same files -- stay in the fast suite.
    """
    for item in items:
        if DATABASE_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.integration)


def pytest_report_header(config):
    """Say which Postgres the database tests will use, on every run.

    Deliberately does **not** provision anything: provisioning is lazy, so that
    `pytest -m "not integration"` (the pre-commit hook) never needs a database at all. This only
    reports where one would come from.
    """
    if explicit := os.environ.get("PROTOPS_TEST_DATABASE_URL"):
        return (f"protops: database tests use PROTOPS_TEST_DATABASE_URL={_safe(explicit)} "
                f"AS GIVEN (that database will be wiped)")
    cluster, source = _cluster_url()
    return (f"protops: database tests create a fresh {PROVISIONED_PREFIX}* database on "
            f"{_safe(cluster)} (from {source})")


def _safe(url: str) -> str:
    """A URL with the password masked, for printing."""
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:
        return "<unparseable>"


def _cluster_url() -> tuple[str, str]:
    """The cluster to create the test database on, and where that choice came from (for messages)."""
    if url := os.environ.get("PROTOPS_TEST_POSTGRES_URL"):
        return url, "PROTOPS_TEST_POSTGRES_URL"
    if url := os.environ.get("DATABASE_URL"):
        return url, "DATABASE_URL — host/port/user only, its database name is ignored"
    return DEFAULT_CLUSTER_URL, "the default throwaway cluster (CONTRIBUTING.md)"


def _sweep_orphans(maintenance, now: float) -> None:
    """Drop provisioned databases left behind by a killed session.

    A session that dies on SIGKILL never reaches its finalizer, so its database survives. The
    creation time is encoded in the name (there is no `pg_database` column for it), which is what
    makes a sweep possible without tracking state anywhere. Only databases older than
    `SWEEP_AFTER_SECONDS` go, so a session running right now is never touched.
    """
    names = maintenance.execute(
        text("SELECT datname FROM pg_database WHERE datname LIKE :like"),
        {"like": PROVISIONED_PREFIX + "%"},
    ).scalars().all()
    for name in names:
        stamp = name[len(PROVISIONED_PREFIX):].split("_")[0]
        if not stamp.isdigit():
            continue                                      # not one of ours; leave it alone
        if now - int(stamp) < SWEEP_AFTER_SECONDS:
            continue                                      # recent: could be a live session
        maintenance.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def _test_database():
    """Create a disposable database for this session and point `DATABASE_URL` at it.

    Yields the provisioned URL. Requested by `db_engine` and by `test_migrations.py`'s
    `clean_schema` -- the two entry points into the database tier. Both must come through here, or
    one of them would run against whatever `DATABASE_URL` happened to hold.

    Setting `os.environ["DATABASE_URL"]` is the mechanism, not a convenience: see the module
    docstring on `alembic/env.py`.
    """
    previous = os.environ.get("DATABASE_URL")

    # The escape hatch: a cluster where we may not CREATE DATABASE. Used as given, and wiped.
    if explicit := os.environ.get("PROTOPS_TEST_DATABASE_URL"):
        os.environ["DATABASE_URL"] = explicit
        try:
            yield explicit
        finally:
            _restore("DATABASE_URL", previous)
        return

    cluster, source = _cluster_url()
    # Connect to `postgres`, never to the database name we were given: that name must stay unopened.
    maintenance_url = make_url(cluster).set(database="postgres")
    name = f"{PROVISIONED_PREFIX}{int(time.time())}_{uuid.uuid4().hex[:8]}"

    maintenance_engine = create_engine(maintenance_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        connection = maintenance_engine.connect()
    except Exception as exc:
        raise pytest.UsageError(
            f"the database tests need a Postgres to create a test database on, and "
            f"{_safe(str(maintenance_url))} (from {source}) could not be reached:\n"
            f"    {type(exc).__name__}: {exc}\n\n"
            f"Start the local stack with `scripts/up.sh`, or point PROTOPS_TEST_POSTGRES_URL at a "
            f"cluster you can create databases on. If the cluster forbids CREATE DATABASE (managed "
            f"Postgres), set PROTOPS_TEST_DATABASE_URL to a database that may be WIPED instead.\n"
            f"To run only the tests that need no database: pytest -m 'not integration'"
        ) from exc

    with connection:
        _sweep_orphans(connection, time.time())
        connection.execute(text(f'CREATE DATABASE "{name}"'))

    provisioned = make_url(cluster).set(database=name).render_as_string(hide_password=False)
    os.environ["DATABASE_URL"] = provisioned
    try:
        yield provisioned
    finally:
        _restore("DATABASE_URL", previous)
        # WITH (FORCE) because the suite leaves pooled connections open (test_migrations.py builds
        # engines it never disposes); it needs Postgres >= 13, and compose and CI both run 16.
        with maintenance_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        maintenance_engine.dispose()


def _restore(name: str, previous: str | None) -> None:
    """Put an env var back the way it was (`monkeypatch` is function-scoped, so this is manual)."""
    if previous is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = previous


@pytest.fixture(scope="session")
def db_engine(_test_database):
    """The provisioned database, migrated to `head`.

    No `downgrade base` at teardown: `_test_database` drops the whole database, which is both safer
    and faster. That matters -- the old teardown dropped every table in whatever `DATABASE_URL`
    named, which is a data-loss event when it names a live database.
    """
    command.upgrade(alembic_config(), "head")
    engine = make_engine()
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def db_session(db_engine):
    # Cheap, idempotent safety net: a no-op if the schema is already at
    # `head` (the common case). Guards against test_migrations.py's own
    # tests — which deliberately exercise upgrade/downgrade as their
    # subject under test — leaving the schema at a non-head revision
    # depending on test execution order.
    command.upgrade(alembic_config(), "head")

    connection = db_engine.connect()
    transaction = connection.begin()
    session_factory = make_session_factory(connection)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
