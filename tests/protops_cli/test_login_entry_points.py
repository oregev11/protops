"""Who reads the login file: `protops_cli.launcher` (bin/protops) only; `python -m protops_cli` never does."""

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"


def whoami(module: str, tmp_path, **env) -> subprocess.CompletedProcess:
    login = tmp_path / "env"
    login.write_text("PROTOPS_API_URL=http://localhost:9\n")
    base = {k: v for k, v in os.environ.items() if not k.startswith("PROTOPS_")}
    return subprocess.run([sys.executable, "-m", module, "whoami"], capture_output=True, text=True, cwd=tmp_path,
                          env={**base, "PYTHONPATH": str(SRC), "PROTOPS_ENV_FILE": str(login), **env})


def test_the_launcher_uses_the_login_over_an_exported_hub(tmp_path):
    out = whoami("protops_cli.launcher", tmp_path, PROTOPS_API_URL="https://stale.example", PROTOPS_API_KEY="k")
    assert "http://localhost:9" in out.stdout and "stale.example" not in out.stdout


def test_python_dash_m_ignores_the_login_so_a_script_keeps_its_own_hub(tmp_path):
    out = whoami("protops_cli", tmp_path, PROTOPS_API_URL="https://script-hub.example")
    assert "script-hub.example" in out.stdout and "localhost:9" not in out.stdout


def test_python_dash_m_with_no_hub_set_does_not_borrow_the_login(tmp_path):
    out = whoami("protops_cli", tmp_path)
    assert out.returncode == 2 and "localhost:9" not in out.stdout + out.stderr


def test_infra_keeps_the_terminals_aws_region_though_the_login_file_has_none(tmp_path):
    """The login names include AWS_REGION, so the login used to drop `export AWS_REGION=…` before `infra apply` saw it."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for tool in ("aws", "terraform", "docker", "curl"):
        (stubs / tool).write_text("#!/usr/bin/env bash\n")
        (stubs / tool).chmod(0o755)
    (tmp_path / "env").write_text("PROTOPS_API_URL=http://localhost:9\n")
    env = {"PYTHONPATH": str(SRC), "PROTOPS_ENV_FILE": str(tmp_path / "env"), "PATH": f"{stubs}:/usr/bin:/bin", "DRY_RUN": "1", "AWS_REGION": "us-east-2"}
    out = subprocess.run([sys.executable, "-m", "protops_cli.launcher", "infra", "apply", "aws"], capture_output=True, text=True, cwd=tmp_path, env=env)
    assert "which AWS region?" not in out.stderr and "[apply]     region us-east-2" in out.stderr, out.stderr
