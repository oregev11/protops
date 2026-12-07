"""`scripts/build_model.sh` builds the shared base a model image starts FROM when it is missing (after `docker rmi`, or on a new
machine); otherwise Docker looks for `protops-hf-base` on Docker Hub and fails with "pull access denied".
The script runs with a fake `docker` first on PATH that only logs, so nothing is built."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def build_esm_if(tmp_path, base_present):
    bin_dir, log = tmp_path / "bin", tmp_path / "docker.log"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(f'#!/usr/bin/env bash\necho "$*" >> {log}\n[ "$1 $2" = "image inspect" ] && exit {0 if base_present else 1}\nexit 0\n')
    docker.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    done = subprocess.run([str(ROOT / "scripts/build_model.sh"), "esm_if"], env=env, capture_output=True, text=True)
    return done, log.read_text().splitlines()


def test_a_missing_base_image_is_built_before_the_model(tmp_path):
    done, calls = build_esm_if(tmp_path, base_present=False)
    builds = [c for c in calls if c.startswith("build ")]
    assert done.returncode == 0, done.stderr
    assert "protops-hf-base is not on this machine" in done.stderr
    assert "docker/hf-base.Dockerfile" in builds[0] and "models/esm_if/Dockerfile" in builds[1]


def test_a_base_image_that_is_there_is_not_rebuilt(tmp_path):
    done, calls = build_esm_if(tmp_path, base_present=True)
    builds = [c for c in calls if c.startswith("build ")]
    assert done.returncode == 0, done.stderr
    assert len(builds) == 1 and "models/esm_if/Dockerfile" in builds[0]
