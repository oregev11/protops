"""A schema mismatch is refused with both versions and the fix (no database needed)."""

import httpx
import pytest

from protops_cli.remote import CliApiError, Remote
from protops_db.schema_version import SCHEMA_HEADER, SchemaMismatch, check_database, code_head, mismatch

OLD = "b4d1f6a8c2e7"   # a real ancestor of the head: `b4d1f6a8c2e7_runs_reproduced_from`


class FakeEngine:
    def __init__(self, head):
        self.head = head


def test_equal_heads_are_fine():
    assert mismatch(code_head(), code_head(), theirs_name="x", ours_name="y") is None


def test_a_database_behind_the_code_says_to_migrate_and_names_both():
    msg = mismatch(OLD, code_head(), theirs_name="the database", ours_name="this CLI")
    assert OLD[:12] in msg and code_head()[:12] in msg and "is behind" in msg and "Migrate" in msg


def test_a_database_ahead_of_the_code_says_to_update_the_code():
    msg = mismatch("0123456789ab", code_head(), theirs_name="the API", ours_name="this CLI")
    assert "is ahead" in msg and "git pull" in msg


def test_an_unmigrated_database_says_to_migrate():
    assert "no schema yet" in mismatch(None, code_head(), theirs_name="the database", ours_name="this CLI")


def test_check_database_raises(monkeypatch):
    monkeypatch.setattr("protops_db.schema_version.db_head", lambda engine: OLD)
    with pytest.raises(SchemaMismatch, match="is behind"):
        check_database(FakeEngine(OLD))


def remote(header):
    headers = {SCHEMA_HEADER: header} if header else {}
    return Remote("http://hub", http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}, headers=headers))))


def test_the_cli_refuses_an_api_at_another_schema():
    with pytest.raises(CliApiError, match="the API at http://hub"):
        remote(OLD).get("/api/v1/runs")


def test_the_cli_accepts_an_api_at_its_schema_or_one_that_sends_no_header():
    assert remote(code_head()).get("/api/v1/runs") == {} and remote(None).get("/api/v1/runs") == {}


@pytest.mark.integration
def test_against_a_real_database_head_is_read_and_a_stale_one_is_refused(db_engine):
    """`db_engine` (tests/conftest.py) is migrated to head: equal passes; stamping an older revision is refused."""
    from sqlalchemy import text

    from protops_db.schema_version import db_head

    assert db_head(db_engine) == code_head()
    check_database(db_engine)
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": OLD})
    try:
        with pytest.raises(SchemaMismatch, match="is behind"):
            check_database(db_engine)
    finally:
        with db_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": code_head()})


def test_a_database_that_is_only_behind_gets_time_to_be_migrated_but_one_that_is_ahead_does_not(monkeypatch):
    """`scripts/up.sh` starts the API before it runs `migrate`: waiting is right for `behind`, wrong for `ahead`."""
    from protops_db.schema_version import wait_for_schema

    heads, slept = iter([None, OLD, code_head()]), []
    monkeypatch.setattr("protops_db.schema_version.db_head", lambda engine: next(heads))
    wait_for_schema(FakeEngine(None), ours_name="this API", timeout_s=60, sleep=slept.append)
    assert len(slept) == 2   # unmigrated, then one revision behind, then at head

    monkeypatch.setattr("protops_db.schema_version.db_head", lambda engine: "0123456789ab")
    with pytest.raises(SchemaMismatch, match="is ahead"):
        wait_for_schema(FakeEngine(None), ours_name="this API", timeout_s=60, sleep=slept.append)
    assert len(slept) == 2   # refused at once

    monkeypatch.setattr("protops_db.schema_version.db_head", lambda engine: None)
    ticks = iter(range(0, 100, 30))
    with pytest.raises(SchemaMismatch, match="no schema yet"):
        wait_for_schema(FakeEngine(None), ours_name="this API", timeout_s=60, sleep=lambda s: None, clock=lambda: next(ticks))


def test_the_cli_command_exits_1_naming_both_revisions_when_the_api_is_at_another_schema(capsys):
    """A `protops` command against an API at another alembic head exits non-zero with both versions."""
    import io

    from protops_cli.main import Context, main

    remote = Remote("http://hub", http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}, headers={SCHEMA_HEADER: OLD}))))
    assert main(["run", "status", "RUN-1"], Context(out=io.StringIO(), remote=remote)) == 1
    err = capsys.readouterr().err
    assert OLD[:12] in err and code_head()[:12] in err
