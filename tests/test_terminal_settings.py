"""The suite ignores the terminal's PROTOPS_* settings: a developer's exported API key must not turn tests into 401s."""

import importlib.util
import os
from pathlib import Path


def test_pytest_configure_drops_the_settings_a_terminal_may_export(monkeypatch):
    spec = importlib.util.spec_from_file_location("suite_conftest", Path(__file__).with_name("conftest.py"))
    conftest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conftest)
    for name in conftest.TERMINAL_SETTINGS:
        monkeypatch.setenv(name, "from-the-terminal")

    conftest.pytest_configure(None)

    assert not [name for name in conftest.TERMINAL_SETTINGS if name in os.environ]
