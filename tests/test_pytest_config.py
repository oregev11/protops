"""Proves the `integration` marker split works.

Runs pytest against itself, in a subprocess, on a tiny throwaway test
file — the thing under test is collection/filtering behavior, which
can't be observed from inside the same pytest run doing the filtering.
"""

import subprocess
import sys
import textwrap
from pathlib import Path

_DUMMY_MODULE = textwrap.dedent(
    """
    import pytest

    def test_unit():
        assert True

    @pytest.mark.integration
    def test_integration():
        assert True
    """
)

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _collect(extra_args: list[str], tmp_path: Path) -> set[str]:
    dummy = tmp_path / "test_dummy.py"
    dummy.write_text(_DUMMY_MODULE)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "--rootdir",
            str(_REPO_ROOT),
            "-c",
            str(_REPO_ROOT / "pyproject.toml"),
            str(dummy),
            *extra_args,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode in (0, 1), result.stdout + result.stderr  # 1 = deselected-only
    return {line.split("::", 1)[1] for line in result.stdout.splitlines() if "::" in line}


def test_integration_marker_is_registered():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-c", str(_REPO_ROOT / "pyproject.toml"), "--markers"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert "integration" in result.stdout


def test_not_integration_excludes_integration_marked_tests(tmp_path):
    collected = _collect(["-m", "not integration"], tmp_path)
    assert collected == {"test_unit"}


def test_plain_run_includes_integration_marked_tests(tmp_path):
    collected = _collect([], tmp_path)
    assert collected == {"test_unit", "test_integration"}
