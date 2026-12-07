"""`protops down` stops nothing and says where to stop protops safely."""

from protops_cli import main as cli


def test_down_prints_how_to_stop_safely_and_exits_1(capsys):
    assert cli.main(["down"]) == 1
    err = capsys.readouterr().err
    assert "docker compose stop" in err and "NEVER add -v" in err and "scripts/cloud/destroy.sh aws" in err


def test_down_does_not_run_anything(monkeypatch):
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("down must not run commands")))
    cli.main(["down"])


def test_down_is_listed_in_the_commands(capsys):
    try:
        cli.main(["--help"])
    except SystemExit:
        pass
    assert "down " in capsys.readouterr().out
