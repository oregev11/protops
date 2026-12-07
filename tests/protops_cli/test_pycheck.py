"""`protops_cli.pycheck`: a clear warning when the CLI runs on the wrong Python."""

import re
from pathlib import Path

from protops_cli.pycheck import PINNED, python_warning


def test_the_pinned_python_gets_no_warning():
    assert python_warning((3, 11, 7)) is None


def test_another_python_is_named_with_the_fix():
    text = python_warning((3, 12, 3))
    assert "3.11" in text and "3.12.3" in text and "pipenv --rm" in text


def test_the_pin_matches_the_pipfile():
    pipfile = (Path(__file__).resolve().parents[2] / "Pipfile").read_text()
    assert re.search(r'python_version = "%s"' % ".".join(map(str, PINNED)), pipfile)
