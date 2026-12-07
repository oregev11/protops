"""The web UI is served at `/` without shadowing the API."""

import re

from fastapi.testclient import TestClient

from protops_app.api import app

client = TestClient(app)


def test_index_is_served_at_root():
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert '<script src="/app.js"' in response.text


def test_static_assets_are_served():
    assert client.get("/app.js").headers["content-type"].startswith(("text/javascript", "application/javascript"))
    assert client.get("/style.css").headers["content-type"].startswith("text/css")


def test_logo_is_served_and_used_in_the_header():
    assert client.get("/logo.png").headers["content-type"] == "image/png"
    assert '<img src="/logo.png"' in client.get("/").text


def test_api_routes_still_win_over_the_ui():
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/nope").status_code == 404


def test_ui_never_uses_innerhtml():
    # Imported annotations are untrusted; the UI must insert them as text.
    assert "innerHTML" not in client.get("/app.js").text


def test_the_workloads_page_is_the_landing_view_and_its_script_is_served():
    page = client.get("/").text
    assert '<script src="/workloads.js"' in page and 'href="#/"' in page and "protops dashboard" in page
    script = client.get("/workloads.js")
    assert script.status_code == 200 and "/api/v1/snapshot" in script.text
    assert client.get("/workloads/index.html").status_code == 404   # the standalone page is gone


def test_a_run_has_a_detail_view_fed_by_the_existing_read_routes():
    script = client.get("/workloads.js").text
    assert "runView" in script and "/api/v1/runs/" in script and '#/runs/' in script
    assert 'parts[0] === "runs"' in client.get("/app.js").text


def test_the_header_shows_the_address_of_the_api_serving_the_page():
    # filled in by app.js from location.host, as text (never innerHTML)
    assert 'id="api-address"' in client.get("/").text
    script = client.get("/app.js").text
    assert 'getElementById("api-address").textContent = `API ${location.host}`' in script


def test_the_runs_table_has_a_started_column():
    """Date and time of a run's start, 'not started' while it is still queued."""
    js = client.get("/workloads.js").text
    assert '["run", "started", "gpu"' in js and "startedCell(r.started_at)" in js and "not started" in js


def test_dashboard_layout_attention_then_runs_and_tools_under_workloads():
    """Runs come second (after 'Needs attention'), every box says in a sentence what it is, Tools sit above Tables."""
    js = client.get("/workloads.js").text
    boxes = re.findall(r'<section[^>]*><h2>(.*?)</h2><p class="muted">(.+?)</p>', js)
    assert [name for name, _ in boxes][:2] == ["Needs attention", "Runs"]
    assert [name for name, _ in boxes] == ["Needs attention", "Runs", "Cloud spend", "Hosts &amp; GPUs", "Runners"]
    html = client.get("/").text
    assert html.index(">Workloads<") < html.index("<h2>Tools</h2>") < html.index(">Tables<")
