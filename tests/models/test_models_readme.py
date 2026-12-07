"""models/README.md lists every committed model in its Models table, so the list can't drift.

Only tracked folders count (`git ls-files`): a model you are still writing, untracked in your checkout, needs no row yet.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def committed_models() -> set[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}   # a pre-commit hook's GIT_DIR must not leak in
    out = subprocess.run(["git", "ls-files", "models/*/adapter.py"], cwd=ROOT, env=env, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return {Path(line).parent.name for line in out.stdout.split()}


def test_every_committed_model_has_a_row_in_the_models_table():
    text = (ROOT / "models" / "README.md").read_text()
    listed = set(re.findall(r"^\| \[`(\w+)`\]\(", text, flags=re.M))
    assert committed_models() == listed
