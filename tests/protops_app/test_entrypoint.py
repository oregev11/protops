"""Unit tests for the role-dispatching entrypoint — no DB/uvicorn needed."""

import pytest

from protops_app import entrypoint


def test_no_args_exits_with_usage():
    with pytest.raises(SystemExit, match="usage"):
        entrypoint.main([])


def test_unknown_role_exits_with_error():
    with pytest.raises(SystemExit, match="unknown role"):
        entrypoint.main(["bogus"])


def test_serve_role_dispatches_to_serve(monkeypatch):
    called = {}
    monkeypatch.setattr(entrypoint, "_serve", lambda: called.setdefault("serve", True))
    entrypoint.main(["serve"])
    assert called == {"serve": True}


def test_migrate_role_dispatches_to_migrate(monkeypatch):
    called = {}
    monkeypatch.setattr(entrypoint, "_migrate", lambda: called.setdefault("migrate", True))
    entrypoint.main(["migrate"])
    assert called == {"migrate": True}


def test_seed_role_dispatches_to_seed(monkeypatch):
    called = {}
    monkeypatch.setattr(entrypoint, "_seed", lambda: called.setdefault("seed", True))
    entrypoint.main(["seed"])
    assert called == {"seed": True}


def test_runner_role_passes_its_args_through(monkeypatch):
    called = {}
    monkeypatch.setattr(entrypoint, "_runner", lambda args: called.setdefault("args", args))
    entrypoint.main(["runner", "--pools", "lab", "--run", "RUN-7"])
    assert called == {"args": ["--pools", "lab", "--run", "RUN-7"]}


def test_the_orchestrator_role_is_gone():
    """The orchestrator is the per-shard loop inside a runner, not a process of its own."""
    with pytest.raises(SystemExit, match="unknown role: 'orchestrator'"):
        entrypoint.main(["orchestrator", "--run-id", "x"])


def test_cli_role_passes_its_args_through(monkeypatch):
    called = {}
    monkeypatch.setattr(entrypoint, "_cli", lambda args: called.setdefault("args", args))
    entrypoint.main(["cli", "run", "list"])
    assert called == {"args": ["run", "list"]}


@pytest.mark.parametrize("console_url", [None, "postgresql+psycopg2://protops_console:pw@host/db"])
def test_migrate_enables_the_console_login_only_when_configured(monkeypatch, console_url):
    from protops_db import database, migrations

    calls = []
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@host/db")
    if console_url:
        monkeypatch.setenv("CONSOLE_DATABASE_URL", console_url)
    else:
        monkeypatch.delenv("CONSOLE_DATABASE_URL", raising=False)
    monkeypatch.setattr(migrations, "upgrade_head", lambda: calls.append("upgrade"))
    monkeypatch.setattr(migrations, "enable_login", lambda engine, url: calls.append(url))
    monkeypatch.setattr(database, "make_engine", lambda url: url)

    entrypoint._migrate()

    assert calls == ["upgrade", *([console_url] if console_url else [])]


def test_serve_writes_the_sky_config_only_for_the_skypilot_launcher(monkeypatch, tmp_path):
    import sys
    import types

    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=lambda *a, **k: None))
    _database_at_head(monkeypatch)
    monkeypatch.setenv("SKYPILOT_CONFIG", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("PROTOPS_SKY_NODE_PROFILE", "node")
    monkeypatch.setenv("PROTOPS_LAUNCHER", "local")
    entrypoint._serve()
    assert not (tmp_path / "config.yaml").exists()
    monkeypatch.setenv("PROTOPS_LAUNCHER", "skypilot")
    entrypoint._serve()
    assert (tmp_path / "config.yaml").exists()


def _database_at_head(monkeypatch):
    monkeypatch.setattr("protops_db.database.make_engine", lambda *a, **k: object())
    monkeypatch.setattr("protops_db.schema_version.wait_for_schema", lambda *a, **k: None)


def test_serve_refuses_a_database_at_another_schema(monkeypatch):
    """The API will not start on a database at a different alembic head; the message names both."""
    import sys
    import types

    from protops_db.schema_version import SchemaMismatch

    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=lambda *a, **k: pytest.fail("started")))
    monkeypatch.setattr("protops_db.database.make_engine", lambda *a, **k: object())

    def refuse(*a, **k):
        raise SchemaMismatch("this API expects schema a, the database is at b")

    monkeypatch.setattr("protops_db.schema_version.wait_for_schema", refuse)
    with pytest.raises(SchemaMismatch, match="expects schema a, the database is at b"):
        entrypoint._serve()
