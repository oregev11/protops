"""The overview of every hub setting (docs/setup.md C.9, infra/aws/terraform.tfvars.example) stays complete and true.

A new Terraform variable or script setting that is not described there fails here, and so does a documented default that is
no longer the code's default: the reader decides from this page before running anything.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VARIABLES = (ROOT / "infra" / "aws" / "variables.tf").read_text()
SETUP = (ROOT / "docs" / "setup.md").read_text()
OVERVIEW = SETUP[SETUP.index("### C.9 "):SETUP.index("## Connecting a terminal to an API")]
EXAMPLE = (ROOT / "infra" / "aws" / "terraform.tfvars.example").read_text()
# set by the scripts or generated, not in the tfvars example: said so in its header
NOT_IN_EXAMPLE = {"region", "budget_email", "api_domain", "allowed_cidrs"}
VARIABLE_NAMES = re.findall(r'^variable "(\w+)"', VARIABLES, re.M)


def default_of(name: str) -> str | None:
    block = re.search(rf'variable "{name}" \{{(.*?)\n\}}', VARIABLES, re.S).group(1)
    found = re.search(r"^\s*default\s*=\s*(.+?)\s*$", block, re.M)
    return found.group(1) if found else None


def table_row(name: str) -> str:
    return next(line for line in OVERVIEW.splitlines() if line.startswith(f"| `{name}` |"))


@pytest.mark.parametrize("name", VARIABLE_NAMES)
def test_every_terraform_variable_has_a_row_in_the_overview(name):
    assert table_row(name)


@pytest.mark.parametrize("name", [n for n in VARIABLE_NAMES if default_of(n) not in (None, "[]", '""')])
def test_the_documented_default_is_the_codes_default(name):
    default = default_of(name)
    row = table_row(name)
    if default.startswith("["):
        assert all(item in row for item in re.findall(r'"([^"]+)"', default))
    else:
        assert default.strip('"') in row, f"{name}: the code says {default}, the row says: {row}"


def test_a_variable_without_a_default_is_documented_as_required():
    assert default_of("region") is None and "none" in table_row("region")


@pytest.mark.parametrize("name", [n for n in VARIABLE_NAMES if n not in NOT_IN_EXAMPLE])
def test_the_tfvars_example_lists_every_variable_with_its_default(name):
    line = next(line for line in EXAMPLE.splitlines() if re.match(rf"# {name}\s+=", line))
    default = default_of(name)
    assert default.replace(" ", "") in line.replace(" ", "").split("#", 2)[1] or default.strip('"') in line


def test_every_setting_the_cloud_scripts_read_from_the_environment_is_in_the_overview():
    names = set()
    for script in (ROOT / "scripts" / "cloud").glob("*.sh"):
        names |= set(re.findall(r"\$\{([A-Z][A-Z_]+):[-=]", script.read_text()))
    names -= {"AWS_DEFAULT_REGION"}   # deliberately not read
    missing = sorted(name for name in names if name not in OVERVIEW)
    assert not missing, f"describe these in docs/setup.md C.9 (table A): {missing}"


def test_the_flags_of_the_cloud_scripts_are_in_the_overview():
    assert "--region" in OVERVIEW and "--state" in OVERVIEW
