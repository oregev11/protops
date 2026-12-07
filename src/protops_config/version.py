"""Which protops code is running: the git commit recorded on every RUN (`runs.git_sha`).

From `PROTOPS_GIT_SHA` when set: the image bakes it in at build time
(`--build-arg GIT_SHA=…`), because `.git` isn't copied into it. Otherwise, from the git
checkout this module sits in, with `-dirty` appended when tracked files have
uncommitted changes, since that run can't be reproduced from the commit alone.
"""

import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def code_version(repo: Path = REPO) -> str | None:
    """The git commit of the running protops code, or None when it can't be told.

    Example:
        >>> code_version()
        '60a2b96f…-dirty'
    """
    if sha := os.environ.get("PROTOPS_GIT_SHA"):
        return sha
    try:
        sha = _git(repo, "rev-parse", "HEAD")
        dirty = _git(repo, "status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.CalledProcessError):
        return None  # no git binary, or not a checkout
    return f"{sha}-dirty" if dirty else sha


def _git(repo: Path, *args: str) -> str:
    # Inherited GIT_DIR / GIT_INDEX_FILE (e.g. inside a git hook) would point git at another repo.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
                          env=env).stdout.strip()
