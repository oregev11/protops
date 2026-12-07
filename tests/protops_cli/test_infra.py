"""`protops infra apply|destroy aws …` runs this checkout's scripts/cloud/ scripts with the arguments unchanged."""

import stat

import pytest

from protops_cli import main as cli


@pytest.fixture
def scripts(tmp_path, monkeypatch):
    """Fake apply.sh / destroy.sh that echo their arguments and the DRY_RUN they were given, and exit 5."""
    paths = {}
    for name in ("apply", "destroy"):
        path = tmp_path / f"{name}.sh"
        path.write_text(f'#!/usr/bin/env bash\necho "{name}: $* dry=${{DRY_RUN:-}}"\nexit 5\n')
        path.chmod(stat.S_IRWXU)
        paths[name] = path
    monkeypatch.setattr(cli, "INFRA_SCRIPTS", paths)
    return paths


@pytest.mark.parametrize("command", ["apply", "destroy"])
def test_the_arguments_reach_the_script_and_its_exit_code_comes_back(scripts, capfd, command):
    assert cli.main(["infra", command, "aws", "--region", "us-east-2"]) == 5
    assert f"{command}: aws --region us-east-2" in capfd.readouterr().out


def test_a_leading_flag_is_not_swallowed_by_the_parser(scripts, capfd):
    assert cli.main(["infra", "destroy", "--region", "us-east-2", "aws"]) == 5
    assert "destroy: --region us-east-2 aws" in capfd.readouterr().out
    cli.main(["infra", "apply", "--help"])
    assert "apply: --help" in capfd.readouterr().out


def test_destroy_flags_and_help_are_the_scripts_own(scripts, capfd):
    cli.main(["infra", "destroy", "aws", "--state", "-h"])
    assert "destroy: aws --state -h" in capfd.readouterr().out


def test_the_environment_reaches_the_script(scripts, capfd, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    cli.main(["infra", "apply", "aws"])
    assert "dry=1" in capfd.readouterr().out


def test_without_the_scripts_it_says_why(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "INFRA_SCRIPTS", {"apply": tmp_path / "nope.sh", "destroy": tmp_path / "nope.sh"})
    assert cli.main(["infra", "apply", "aws"]) == 1
    assert "protops checkout" in capsys.readouterr().err


def test_infra_is_listed_in_the_commands():
    assert "infra" in cli.build_parser().format_help()


def test_up_aws_runs_apply_with_the_other_arguments(scripts, capfd, monkeypatch):
    """#229: `protops up --aws --region R` is `infra apply aws --region R`."""
    monkeypatch.setenv("DRY_RUN", "1")
    assert cli.main(["up", "--region", "us-east-2", "--aws"]) == 5
    assert "apply: aws --region us-east-2 dry=1" in capfd.readouterr().out
