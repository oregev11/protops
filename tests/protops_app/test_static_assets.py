"""The web UI is self-contained: 3Dmol.js is served from `static/vendor/`, never from a CDN."""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from protops_app.api import app

client = TestClient(app)


def test_index_loads_3dmol_from_the_hub_itself():
    html = client.get("/").text
    assert '<script src="/vendor/3Dmol-min.js"' in html
    assert not re.search(r'(?:src|href)="https?://', html), "the page must work offline: no external scripts or styles"


def test_the_vendored_library_and_its_licence_are_served():
    library = client.get("/vendor/3Dmol-min.js")
    assert library.status_code == 200 and b"$3Dmol" in library.content
    assert "BSD-3-Clause" in client.get("/vendor/3Dmol.LICENSE.txt").text


def test_the_run_page_wires_the_list_to_the_viewer_through_the_api():
    script = client.get("/workloads.js").text
    assert "/api/v1/structures?run=" in script and "/api/v1/structures/${encodeURIComponent(row.hid)}" in script
    assert "$3Dmol.createViewer" in script


def test_the_runs_table_lists_each_shards_number_in_the_run_first():
    """The shard cell is a table whose first column is the shard's index within its run ("0/3")."""
    js = (Path(__file__).resolve().parents[2] / "src/protops_app/static/workloads.js").read_text()
    assert 'const shardsTable' in js and '["#", "shard", "status", "runner", "device"]' in js
    assert js.index("${s.index}</b>/${r.n_shards}") < js.index("esc(s.hid)")


def _node(expression: str) -> str:
    """Evaluate `expression` against static/structure_view.js with node (skips the test where node is missing)."""
    import shutil
    import subprocess

    import pytest

    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = Path(__file__).resolve().parents[2] / "src/protops_app/static/structure_view.js"
    code = f"const m = require({str(script)!r}); console.log(JSON.stringify({expression}))"
    return subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout.strip()


def test_ca_only_structures_are_detected_by_their_atom_names():
    """Proteina PDBs hold only CA atoms; anything with N/C/O backbone atoms keeps the cartoon."""
    assert _node('m.isCaOnly([{atom:"CA"},{atom:"CA"}])') == "true"
    assert _node('m.isCaOnly([{atom:"N"},{atom:"CA"},{atom:"C"},{atom:"O"}])') == "false"
    assert _node('m.isCaOnly([{atom:"CA"},{atom:"CB"}])') == "false"
    assert _node("m.isCaOnly([])") == "false"


def test_trace_colours_run_blue_to_red_along_a_chain_and_per_chain_otherwise():
    assert _node('[m.traceColor("spectrum",0,0,10), m.traceColor("spectrum",0,9,10)]') == "[255,16711680]"
    assert _node('m.traceColor("chain",0,0,10) !== m.traceColor("chain",1,0,10)') == "true"


def test_both_viewers_use_the_shared_structure_style():
    for name in ("app.js", "workloads.js"):
        assert "showStructure(" in client.get(f"/{name}").text
    assert '<script src="/structure_view.js"' in client.get("/").text


def test_the_workloads_page_can_clear_finished_runs():
    script = client.get("/workloads.js").text
    assert 'id="clear-finished"' in script and "/api/v1/runs/${path}" in script and "data-clear=" in script
