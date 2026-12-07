"""CI that runs on a pull request from a fork must not hand fork code any secret or write access.

Rules checked on every workflow in .github/workflows/:
  - no `pull_request_target` and no `workflow_run` trigger (they run with secrets against fork-controlled input);
  - a workflow triggered by `pull_request` has no `secrets.` other than GITHUB_TOKEN and declares read-only `permissions`;
  - the release workflow runs on tags only.
One-liner: `pipenv run pytest tests/test_workflows_fork_safe.py -q`
"""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parents[1] / ".github" / "workflows").glob("*.yml"))


def triggers(path):
    doc = yaml.safe_load(path.read_text())
    on = doc.get("on", doc.get(True))      # YAML 1.1 reads a bare `on:` key as the boolean True
    return doc, (set(on) if isinstance(on, (dict, list)) else {on})


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_trigger_that_runs_fork_input_with_secrets(path):
    _, on = triggers(path)
    assert not on & {"pull_request_target", "workflow_run"}, f"{path.name}: runs with secrets on fork-controlled input"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_a_workflow_that_runs_on_pull_requests_is_read_only_and_secretless(path):
    doc, on = triggers(path)
    if "pull_request" not in on:
        pytest.skip("does not run on pull requests")
    secrets = set(re.findall(r"secrets\.([A-Za-z_]+)", path.read_text())) - {"GITHUB_TOKEN"}
    assert secrets == set(), f"{path.name} reads secrets {secrets} on pull_request"
    assert doc.get("permissions") == {"contents": "read"}, f"{path.name} must declare read-only permissions"


def test_the_release_workflow_runs_on_tags_only():
    release = next((p for p in WORKFLOWS if p.name == "release.yml"), None)
    if release is None:
        pytest.skip("no release workflow")
    _, on = triggers(release)
    assert on == {"push"} and "tags" in yaml.safe_load(release.read_text())[True]["push"]
