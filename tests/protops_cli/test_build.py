"""`protops build <model>` runs this checkout's scripts/build_model.sh; `protops build runner` builds the protops image with its commit."""

import stat
import subprocess

import pytest

from protops_cli import main as cli


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A fake checkout: a build script that echoes its arguments, and three model folders (one without a Dockerfile)."""
    script = tmp_path / "scripts" / "build_model.sh"
    script.parent.mkdir()
    script.write_text('#!/usr/bin/env bash\necho "built: $*"\nexit 4\n')
    script.chmod(stat.S_IRWXU)
    for name in ("mock_model", "esm2"):
        (tmp_path / "models" / name).mkdir(parents=True)
        (tmp_path / "models" / name / "Dockerfile").write_text("FROM scratch\n")
    (tmp_path / "models" / "template").mkdir()   # no Dockerfile: not buildable
    monkeypatch.setattr(cli, "BUILD_SCRIPT", script)
    return script


def test_build_passes_the_model_to_the_script_and_returns_its_exit_code(checkout, capfd):
    assert cli.main(["build", "mock_model"]) == 4
    assert "built: mock_model" in capfd.readouterr().out


def test_build_without_a_model_lists_the_ones_that_can_be_built(checkout, capsys):
    assert cli.main(["build"]) == 2
    assert "one of: runner esm2 mock_model" in capsys.readouterr().err   # the folder without a Dockerfile is not offered


def test_build_without_the_script_says_why(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "BUILD_SCRIPT", tmp_path / "missing.sh")
    assert cli.main(["build", "mock_model"]) == 1
    assert "protops checkout" in capsys.readouterr().err


def test_build_is_listed_in_the_commands(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "build " in capsys.readouterr().out


def test_build_runner_stamps_the_checkout_commit_into_the_compose_build(tmp_path, monkeypatch, capsys):
    (tmp_path / "docker-compose.yml").write_text("services: {}\n")
    monkeypatch.setattr(cli, "SCRIPTS", tmp_path / "scripts")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs.get("cwd")))
        return subprocess.CompletedProcess(command, 0, stdout="abc123def4567890\n")

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    assert cli.main(["build", "runner"]) == 0
    assert calls[-1] == (["docker", "compose", "build", "--build-arg", "GIT_SHA=abc123def4567890", "api"], tmp_path)
    assert "commit abc123def456" in capsys.readouterr().err


def test_build_runner_without_a_checkout_says_why(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "SCRIPTS", tmp_path / "scripts")
    assert cli.main(["build", "runner"]) == 1
    assert "protops checkout" in capsys.readouterr().err
