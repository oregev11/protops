"""The runner/orchestrator split: the runner calls the orchestrator, never the reverse."""

import ast
import logging
from pathlib import Path

import protops_orchestrator
from protops_orchestrator.runlog import RunLog


def test_orchestrator_does_not_import_the_runner():
    modules = set()
    for path in Path(protops_orchestrator.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add(node.module or "")
    assert not {m for m in modules if m.split(".")[0] == "protops_runner"}


def test_runner_log_lines_reach_the_run_log():
    run_log = RunLog("RUN-7")
    with run_log.attached():
        logging.getLogger("protops_runner.runner").info("RNR-1 claimed SHD-1")

    assert run_log.lines and "protops_runner.runner: RNR-1 claimed SHD-1" in run_log.lines[0]
