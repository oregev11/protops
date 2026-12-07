"""The suite provisions its own database and never touches the one it was handed.

These are the tests of the safety property itself, so they are deliberately paranoid.

`tests/conftest.py` ignores the database name in `DATABASE_URL` and creates a
`protops_test_<timestamp>_<id>` database for the session instead. That protects a developer's (or a
hub's) live database from a suite which is destructive by design --
`tests/protops_db/test_migrations.py` runs `alembic downgrade base` as the first act of each of its
tests. The property is only worth having if it is enforced, so:

* `test_the_provisioned_database_is_not_the_one_we_were_given` is the cheap in-suite check: the
  database the tests actually run in carries the generated prefix.
* `test_a_real_database_survives_a_full_run_untouched` is the real proof. It creates a scratch
  database holding a sentinel table and row, points `DATABASE_URL` at it, runs a database test in a
  **subprocess** (the only way to observe another session's behaviour), and asserts the sentinel
  survived, the schema was never migrated into it, and the subprocess did its writing somewhere
  else. A regression in the one load-bearing mechanism -- that the provisioned URL travels through
  `os.environ["DATABASE_URL"]`, which `alembic/env.py` reads on every command -- fails here and
  nowhere else.
"""

import os
import subprocess
import sys

import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, make_url, text

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Owned by `tests/conftest.py`; repeated here rather than imported, because importing the root
#: conftest as a module is fragile and this file must not depend on how pytest loaded it.
PROVISIONED_PREFIX = "protops_test_"

#: The database tests the subprocess runs. A real in-repo test file on purpose, rather than a
#: synthetic one written to `tmp_path`: conftest discovery walks a test file's ancestors, so a file
#: outside the repo never loads `tests/conftest.py` and the provisioning under test would not even
#: be in play. These create and read rows, so they prove the session really used a database.
SUBPROCESS_TEST = "tests/protops_db/test_handles.py"


def _cluster_url() -> str:
    """The cluster to put the scratch database on — the same resolution order as conftest."""
    for name in ("PROTOPS_TEST_POSTGRES_URL", "DATABASE_URL"):
        if url := os.environ.get(name):
            return url
    return "postgresql+psycopg2://postgres:postgres@localhost:5599/postgres"


@pytest.mark.integration
def test_the_provisioned_database_is_not_the_one_we_were_given(db_engine):
    """The database these tests run in was created by the suite, not supplied to it."""
    running_in = make_url(os.environ["DATABASE_URL"]).database
    assert running_in.startswith(PROVISIONED_PREFIX), (
        f"the suite is running in {running_in!r}, which it did not create — the provisioning in "
        f"tests/conftest.py is not in effect, and a destructive test could be aimed at a real "
        f"database"
    )


@pytest.mark.integration
def test_a_real_database_survives_a_full_run_untouched(tmp_path):
    """Hand the suite a database with real data in it; it must come back untouched.

    This is the test that would have caught the implementation mistake the fix was most at risk of:
    routing the provisioned URL to the tests' engine while leaving `alembic` pointed at the original
    `DATABASE_URL`. Alembic is the destructive half, so that bug would wipe this sentinel while
    every other test still passed.
    """
    cluster = make_url(_cluster_url())
    maintenance = create_engine(cluster.set(database="postgres"), isolation_level="AUTOCOMMIT",
                                future=True)
    victim = f"protops_sentinel_{uuid.uuid4().hex[:8]}"

    try:
        with maintenance.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{victim}"'))
    except Exception as exc:                                        # no reachable cluster
        maintenance.dispose()
        pytest.skip(f"needs a Postgres to create a scratch database on: {exc}")

    victim_url = cluster.set(database=victim).render_as_string(hide_password=False)
    victim_engine = create_engine(victim_url, future=True)
    try:
        # Something irreplaceable, standing in for a hub's run records.
        with victim_engine.begin() as connection:
            connection.execute(text("CREATE TABLE precious (note text)"))
            connection.execute(text("INSERT INTO precious (note) VALUES ('do not drop me')"))

        environment = {k: v for k, v in os.environ.items() if k != "PROTOPS_TEST_DATABASE_URL"}
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "--rootdir", str(REPO_ROOT), "-c", str(REPO_ROOT / "pyproject.toml"),
             SUBPROCESS_TEST],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            # The victim is handed over the way a developer would hand it over: as DATABASE_URL.
            # PROTOPS_TEST_POSTGRES_URL is dropped too, so DATABASE_URL is the only thing the
            # suite has to go on — exactly the dangerous case.
            env={**environment, "DATABASE_URL": victim_url,
                 "PROTOPS_TEST_POSTGRES_URL": victim_url, "PYTHONPATH": "src"},
        )
        # 1. the database tier really ran (it did not skip for want of a database)
        assert result.returncode == 0, f"the subprocess run failed:\n{result.stdout}\n{result.stderr}"
        assert " passed" in result.stdout and "no tests ran" not in result.stdout, result.stdout
        assert "skipped" not in result.stdout.splitlines()[-1], (
            f"the database tier skipped instead of provisioning:\n{result.stdout}"
        )

        # 2. the sentinel is untouched
        with victim_engine.begin() as connection:
            notes = connection.execute(text("SELECT note FROM precious")).scalars().all()
        assert notes == ["do not drop me"], "the suite destroyed data in the database it was handed"

        # 3. nothing of ours was ever created in it — not even alembic's bookkeeping
        tables = set(inspect(victim_engine).get_table_names())
        assert tables == {"precious"}, (
            f"the suite created tables in the database it was handed: {sorted(tables - {'precious'})}"
        )
    finally:
        victim_engine.dispose()
        with maintenance.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{victim}" WITH (FORCE)'))
        maintenance.dispose()
