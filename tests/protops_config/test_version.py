"""`code_version()`: the protops commit recorded on every run (`runs.git_sha`)."""

import os
import subprocess

import pytest

from protops_config.version import code_version


def _clean_env() -> dict:
    """No inherited GIT_* vars: under the pre-commit hook they'd aim git at the real repo."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=_clean_env())


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A one-commit git checkout, with PROTOPS_GIT_SHA unset."""
    monkeypatch.delenv("PROTOPS_GIT_SHA", raising=False)
    git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("x = 1\n")
    git(tmp_path, "add", "a.py")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    return tmp_path


def head(repo) -> str:
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                          env=_clean_env()).stdout.strip()


def test_the_image_build_arg_wins(repo, monkeypatch):
    monkeypatch.setenv("PROTOPS_GIT_SHA", "abc123")
    assert code_version(repo) == "abc123"


def test_a_clean_checkout_gives_its_commit(repo):
    (repo / "notes.txt").write_text("untracked files don't count\n")
    assert code_version(repo) == head(repo)


def test_uncommitted_changes_mark_it_dirty(repo):
    (repo / "a.py").write_text("x = 2\n")
    assert code_version(repo) == f"{head(repo)}-dirty"


def test_outside_a_checkout_it_is_unknown(tmp_path, monkeypatch):
    monkeypatch.delenv("PROTOPS_GIT_SHA", raising=False)
    assert code_version(tmp_path) is None
