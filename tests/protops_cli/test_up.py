"""`protops up` runs this checkout's scripts/up.sh with the user's own flags."""

import stat

import pytest

from protops_cli import main as cli


@pytest.fixture
def script(tmp_path, monkeypatch):
    path = tmp_path / "up.sh"
    path.write_text('#!/usr/bin/env bash\necho "args: $*"\nexit 3\n')
    path.chmod(stat.S_IRWXU)
    monkeypatch.setattr(cli, "UP_SCRIPT", path)
    return path


def test_up_passes_every_flag_to_the_script_and_returns_its_exit_code(script, capfd):
    assert cli.main(["up", "--lab", "--gpus", "0,1", "--gpu-type", "A10G"]) == 3
    assert "args: --lab --gpus 0,1 --gpu-type A10G" in capfd.readouterr().out


def test_up_help_is_the_scripts_own(script, capfd):
    cli.main(["up", "--help"])
    assert "args: --help" in capfd.readouterr().out


def test_up_without_the_script_says_why(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "UP_SCRIPT", tmp_path / "missing.sh")
    assert cli.main(["up"]) == 1
    assert "protops checkout" in capsys.readouterr().err


def test_up_is_listed_in_the_commands(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "up " in capsys.readouterr().out
