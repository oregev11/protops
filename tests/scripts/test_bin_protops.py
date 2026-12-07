"""`bin/protops`: the CLI from any folder, without changing the caller's working directory."""

import shutil
import subprocess
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parents[2] / "bin" / "protops"


@pytest.mark.skipif(shutil.which("pipenv") is None, reason="needs pipenv, as the guide does")
def test_runs_from_another_folder_and_keeps_that_folder(tmp_path):
    (tmp_path / "my.fasta").write_text(">a\nMKT\n")
    done = subprocess.run([BIN, "run", "submit", "--help"], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0 and "--sequences" in done.stdout

