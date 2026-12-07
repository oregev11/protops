"""Scripts that touch a real hub take `--env FILE` and never the terminal's own settings."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NEEDS_ENV = [("cloud/smoke.sh", ["aws"]), ("cloud/restart_api.sh", ["aws"]), ("lab/smoke.sh", ["--ssh", "u@h"])]


def run(script, args, tmp_path, **env):
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PROTOPS_", "AWS_"))}
    return subprocess.run([str(ROOT / "scripts" / script), *args], capture_output=True, text=True, timeout=30, cwd=tmp_path,
                          env={**base, "DRY_RUN": "1", **env})


@pytest.mark.parametrize("script, args", NEEDS_ENV, ids=lambda v: v if isinstance(v, str) else " ".join(v))
def test_a_hub_script_without_env_stops_and_says_how(script, args, tmp_path):
    out = run(script, args, tmp_path)
    assert out.returncode != 0 and "--env FILE" in out.stderr


@pytest.mark.parametrize("script, args", NEEDS_ENV[:2], ids=lambda v: v if isinstance(v, str) else " ".join(v))
def test_a_terminals_own_hub_does_not_stand_in_for_env(script, args, tmp_path):
    out = run(script, args, tmp_path, PROTOPS_API_URL="https://stale.example", PROTOPS_API_KEY="k", AWS_REGION="us-east-2")
    assert out.returncode != 0 and "--env FILE" in out.stderr


def test_a_hub_script_refuses_before_it_touches_aws_or_docker(tmp_path):
    stubs, calls = tmp_path / "bin", tmp_path / "calls.log"
    stubs.mkdir()
    for tool in ("aws", "docker", "curl", "terraform"):
        (stubs / tool).write_text(f'#!/usr/bin/env bash\necho "{tool} $*" >> {calls}\n')
        (stubs / tool).chmod(0o755)
    for script, args in NEEDS_ENV:
        out = run(script, args, tmp_path, PATH=f"{stubs}:/usr/bin:/bin")
        assert out.returncode != 0 and "--env FILE" in out.stderr, script
    assert not calls.exists(), f"a script called out before checking --env: {calls.read_text()}"
