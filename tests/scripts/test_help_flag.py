"""`--help` on any script prints its usage and exits 0 before doing anything: a person typing it on `destroy.sh` or
`allow-my-ip.sh` to see what they do must never start them (a script that ignored it once tried to treat `--help` as a CIDR).

The scripts run with fake `aws`, `terraform`, `docker`, `pipenv`, ... first on PATH and no AWS settings, so even a script
that regresses cannot reach a real account, Docker or the live hub: it only leaves a line in the fakes' log, which fails the test.
"""
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
# the entry points a person runs by name; lib.sh files are sourced, lab/ has their own subcommands
NAMES = ["build_base.sh", "build_model.sh", "smoke_model.sh", "up.sh",
         *(f"cloud/{n}.sh" for n in ("apply", "destroy", "env", "bootstrap", "host", "allow-my-ip", "restart_api", "smoke"))]
FAKES = ("aws", "terraform", "docker", "pipenv", "curl", "ssh", "git", "openssl")


@pytest.fixture
def fake_tools(tmp_path):
    bin_dir, log = tmp_path / "fakebin", tmp_path / "called"
    bin_dir.mkdir()
    for name in FAKES:
        tool = bin_dir / name
        tool.write_text(f'#!/bin/sh\necho "{name} $@" >> "{log}"\nexit 1\n')
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    return {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}, log


@pytest.mark.parametrize("name", NAMES)
def test_help_prints_the_usage_and_exits_zero(name, fake_tools):
    env, log = fake_tools

    done = subprocess.run(["bash", str(SCRIPTS / name), "--help"], capture_output=True, text=True, timeout=20,
                          stdin=subprocess.DEVNULL, env=env)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip(), "no usage printed"
    assert "] FAILED" not in done.stderr   # lib.sh's failure line
    assert not log.exists(), f"--help ran: {log.read_text()}"
