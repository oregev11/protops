"""docs/third-party-licences.md lists every locked Python package, and no package is copyleft-blocked or without a licence.

Needs the project environment (`pipenv install --dev`): the licence is read from each installed package's metadata.
One-liner: `pipenv run pytest tests/test_third_party_licences.py -q`
"""

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("audit_licences", ROOT / "scripts" / "audit_licences.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

DOC = (ROOT / "docs" / "third-party-licences.md").read_text()
TABLE = DOC.split("<!-- licence-table:start -->")[1].split("<!-- licence-table:end -->")[0]


def test_the_doc_has_a_row_for_every_locked_package_and_no_extra_ones():
    lock = json.loads((ROOT / "Pipfile.lock").read_text())
    locked = {name.lower() for section in ("default", "develop") for name in lock[section]}
    listed = {m.group(1).lower() for m in re.finditer(r"^\| ([A-Za-z0-9_.-]+) \|", TABLE, re.M)} - {"package"}
    assert locked - listed == set(), "add these to the table (scripts/audit_licences.py --markdown)"
    assert listed - locked == set(), "remove these from the table: no longer locked"


def test_no_locked_package_is_copyleft_blocked_or_unlicensed():
    rows = audit.rows(ROOT / "Pipfile.lock")
    if any(licence.startswith("NOT INSTALLED") for _, _, licence, _ in rows):
        pytest.skip("run `pipenv install --dev`: some locked packages are not installed here")
    bad = [(name, licence) for name, _, licence, _ in rows if audit.verdict(licence) in ("blocked", "unknown")]
    assert bad == []


def test_the_verdicts():
    assert audit.verdict("GPL-3.0-only") == "blocked" and audit.verdict("AGPL-3.0") == "blocked"
    assert audit.verdict("CC BY-NC 4.0") == "blocked" and audit.verdict("UNKNOWN") == "unknown"
    assert audit.verdict("GNU Library or Lesser General Public License (LGPL)") == "weak copyleft"
    assert audit.verdict("MIT") == "ok" and audit.verdict("Apache-2.0 OR BSD-3-Clause") == "ok"
