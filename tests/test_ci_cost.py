"""tests.yml stays inside the Free plan's private-repo minutes: superseded runs are cancelled, dependencies are cached, and the full
suite runs only where it is the merge gate.

Checks the workflow file (the workflow itself can only run on GitHub). One-liner: `pipenv run pytest tests/test_ci_cost.py -q`
"""

import re
from pathlib import Path

import pytest
import yaml

PATH = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "tests.yml"
DOC = yaml.safe_load(PATH.read_text())
JOBS = DOC["jobs"]


def runs_when(job, event, base):
    """Evaluate the small `if:` expressions used here for a pull_request into `base` (or a push)."""
    expr = str(JOBS[job]["if"]).removeprefix("${{").removesuffix("}}").strip()
    expr = re.sub(r"startsWith\(github\.base_ref, '([^']+)'\)", lambda m: str(base.startswith(m.group(1))), expr)
    expr = expr.replace("github.event_name", repr(event)).replace("github.base_ref", repr(base))
    return eval(expr.replace("&&", " and ").replace("||", " or ").replace("!", " not ").replace("not =", "!="))


def test_a_newer_push_cancels_the_run_for_the_older_one_but_never_on_main():
    assert DOC["concurrency"]["group"] == "${{ github.workflow }}-${{ github.ref }}"
    assert "pull_request" in DOC["concurrency"]["cancel-in-progress"]


@pytest.mark.parametrize("job", ["fast", "test"])
def test_dependencies_are_cached(job):
    setup = [s for s in JOBS[job]["steps"] if str(s.get("uses", "")).startswith("actions/setup-python")][0]
    assert setup["with"]["cache"] == "pipenv"
    steps = [s.get("run", s.get("uses", "")) for s in JOBS[job]["steps"]]
    assert steps.index("pipx install pipenv") < [i for i, s in enumerate(steps) if s.startswith("actions/setup-python")][0]


@pytest.mark.parametrize("event, base, full", [
    ("pull_request", "dev", True), ("pull_request", "main", True), ("pull_request", "epic/some-epic", True),
    ("pull_request", "some-ticket-branch", False), ("push", "", True),
])
def test_exactly_one_tier_runs_and_the_full_suite_gates_dev_main_and_epics(event, base, full):
    assert runs_when("test", event, base) is full
    assert runs_when("fast", event, base) is (not full)


def test_the_fast_tier_needs_no_database_and_the_full_tier_runs_everything():
    assert "services" not in JOBS["fast"] and "postgres" in JOBS["test"]["services"]
    commands = {job: [s["run"] for s in JOBS[job]["steps"] if "pytest" in s.get("run", "")] for job in ("fast", "test")}
    assert commands == {"fast": ['pipenv run pytest -m "not integration"'], "test": ["pipenv run pytest"]}
