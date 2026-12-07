"""scripts/cloud/s3.sh looks inside the hub's bucket, read-only (the aws calls are only printed here: DRY_RUN=1)."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def s3(args, tmp_path, **env):
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "AWS_", "STORAGE_"))}
    return subprocess.run([str(ROOT / "scripts/cloud/s3.sh"), *args], capture_output=True, text=True, timeout=30, cwd=tmp_path,
                          env={**base, "DRY_RUN": "1", **env})


def test_ls_is_the_default_and_lists_the_bucket_top(tmp_path):
    out = s3(["--bucket", "b", "--region", "us-east-2"], tmp_path)
    assert out.returncode == 0 and "aws s3 ls s3://b/ --human-readable" in out.stderr


def test_du_and_get_build_the_right_aws_command(tmp_path):
    assert "ls s3://b/runs --recursive --human-readable --summarize" in s3(["du", "runs", "--bucket", "b"], tmp_path, AWS_REGION="us-east-2").stderr
    assert "cp s3://b/runs/RUN-1 ./here/ --recursive" in s3(["get", "runs/RUN-1", "./here", "--bucket", "b"], tmp_path, AWS_REGION="us-east-2").stderr


def test_the_bucket_may_come_from_the_environment(tmp_path):
    assert "s3://from-env" in s3(["ls"], tmp_path, AWS_REGION="us-east-2", STORAGE_S3_BUCKET="from-env").stderr


def test_without_a_region_it_stops_and_says_so(tmp_path):
    out = s3(["ls", "--bucket", "b"], tmp_path)
    assert out.returncode != 0 and "which AWS region" in out.stderr


def test_an_unknown_command_and_a_get_without_path_fail(tmp_path):
    assert "unknown command" in s3(["rm", "--bucket", "b"], tmp_path, AWS_REGION="us-east-2").stderr
    assert "get needs a PATH" in s3(["get", "--bucket", "b"], tmp_path, AWS_REGION="us-east-2").stderr


def test_a_dry_run_needs_neither_aws_nor_terraform_installed(tmp_path):
    bare = tmp_path / "bin"   # a PATH with no aws and no terraform: what a clean machine has
    bare.mkdir()
    for tool in ("bash", "env", "dirname", "date", "printf", "cat", "sed", "tr", "basename"):
        src = subprocess.run(["bash", "-c", f"command -v {tool}"], capture_output=True, text=True).stdout.strip()
        if src:
            (bare / tool).symlink_to(src)
    out = s3(["--bucket", "b", "--region", "us-east-2"], tmp_path, PATH=str(bare))
    assert out.returncode == 0, out.stderr
    assert "aws s3 ls s3://b/ --human-readable" in out.stderr
