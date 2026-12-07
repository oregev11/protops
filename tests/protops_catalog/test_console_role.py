"""The SQL console's least-privilege login, on real Postgres.

Logs in as a throwaway role that inherits `protops_console`, so the
shared role's own password (cluster-wide) is never touched.
"""

import os
import uuid

import pytest
from sqlalchemy import make_url

from protops_catalog.api import _console_session_factory, get_console_session
from protops_db.migrations import enable_login

#: Unique per session: a Postgres role is **cluster-wide**, not per database, so the suite's
#: per-session test database does not isolate it. Two sessions on one cluster — two
#: worktrees, or a developer and CI against the same Postgres — would otherwise create and
#: `DROP ROLE` the same name and break each other. No test asserts on the literal name.
TEST_ROLE = f"protops_console_test_{uuid.uuid4().hex[:6]}"


@pytest.fixture
def console_api(api, db_engine, monkeypatch):
    with db_engine.begin() as conn:
        conn.exec_driver_sql(f"DROP ROLE IF EXISTS {TEST_ROLE}")
        conn.exec_driver_sql(f"CREATE ROLE {TEST_ROLE} IN ROLE protops_console")
    url = make_url(os.environ["DATABASE_URL"]).set(username=TEST_ROLE, password="console-test")
    url = url.render_as_string(hide_password=False)
    enable_login(db_engine, url)
    monkeypatch.setenv("CONSOLE_DATABASE_URL", url)
    _console_session_factory.cache_clear()
    yield api
    _console_session_factory().kw["bind"].dispose()
    _console_session_factory.cache_clear()
    with db_engine.begin() as conn:
        conn.exec_driver_sql(f"DROP ROLE {TEST_ROLE}")


@pytest.mark.integration
def test_enable_login_refuses_a_superuser(db_engine):
    superuser_url = make_url(os.environ["DATABASE_URL"]).render_as_string(hide_password=False)
    with pytest.raises(ValueError, match="superuser"):
        enable_login(db_engine, superuser_url)


def _query(api, sql):
    return api.post("/api/query", json={"sql": sql})


@pytest.mark.integration
def test_console_can_read_catalog_tables(console_api):
    response = _query(console_api, "SELECT count(*) AS n FROM sequences")
    assert response.status_code == 200


@pytest.mark.integration
@pytest.mark.parametrize(
    "sql",
    ["SELECT pg_read_file('/etc/hostname')", "SELECT set_config('role', 'postgres', true)"],
)
def test_superuser_only_calls_are_denied(console_api, sql):
    response = _query(console_api, sql)
    assert response.status_code == 400
    assert "permission denied" in response.json()["detail"]


@pytest.mark.integration
def test_console_cannot_kill_other_sessions(console_api, db_engine):
    with db_engine.connect() as victim:
        pid = victim.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()

        response = _query(console_api, f"SELECT pg_terminate_backend({pid})")

        assert response.status_code == 400
        assert victim.exec_driver_sql("SELECT 1").scalar_one() == 1


def test_console_falls_back_to_the_app_session_with_a_warning(monkeypatch, caplog):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@host/db")
    monkeypatch.delenv("CONSOLE_DATABASE_URL", raising=False)
    _console_session_factory.cache_clear()
    app_session = object()

    assert next(get_console_session(app_session)) is app_session
    assert "CONSOLE_DATABASE_URL is not set" in caplog.text
    _console_session_factory.cache_clear()
