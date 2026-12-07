"""`protops seed` runs the compose `seed` service of this checkout."""

import subprocess

import protops_cli.main as cli


def test_seed_runs_the_compose_seed_service_from_the_checkout_root(tmp_path, monkeypatch):
    (tmp_path / "docker-compose.yml").write_text("services: {}\n")
    monkeypatch.setattr(cli, "SCRIPTS", tmp_path / "scripts")
    calls = []
    monkeypatch.setattr(cli.subprocess, "run", lambda command, **kw: calls.append((command, kw.get("cwd"))) or subprocess.CompletedProcess(command, 3))
    assert cli.main(["seed"]) == 3   # the exit code of docker compose
    assert calls == [(["docker", "compose", "run", "--rm", "--build", "seed"], tmp_path)]


def test_seed_without_a_checkout_says_why(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "SCRIPTS", tmp_path / "scripts")
    assert cli.main(["seed"]) == 1
    assert "protops checkout" in capsys.readouterr().err


def test_seed_is_listed_in_the_commands(capsys):
    assert "seed" in cli.build_parser().format_help()
