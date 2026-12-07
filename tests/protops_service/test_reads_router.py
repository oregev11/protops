"""The API's read routes for the CLI: wiring over the real formatters. Real DB for the rows."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session
from protops_config.config import ApiAuthConfig
from protops_core import ScoreValue
from protops_db.models import Score, SequenceRow
from protops_db.runs import create_run, set_run_status
from protops_service.routers.runner import install_error_handlers
from protops_service.routers.runs import router, runners_router
from protops_service.tokens import get_auth_config, mint

pytestmark = pytest.mark.integration


@pytest.fixture
def api(db_session):
    run = create_run(db_session, model_name="mock-model", model_version="0.2", task="score", params={})
    sequence = SequenceRow.new_reference("MKTAYIAK", source="test")
    db_session.add(sequence)
    db_session.flush()
    db_session.add(Score(run_id=run.id, sequence_id=sequence.id, metric="length", value=8.0))
    set_run_status(db_session, run.id, "running")
    db_session.flush()
    app = FastAPI()
    app.include_router(router)
    app.include_router(runners_router)
    install_error_handlers(app)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_auth_config] = lambda: ApiAuthConfig(secrets=("reads",))
    return type("A", (), dict(client=TestClient(app), run=run, app=app, session=db_session))


def test_status_is_the_run_status_text_with_what_wait_needs(api):
    body = api.client.get(f"/api/v1/runs/{api.run.hid}/status").json()
    assert body["hid"] == api.run.hid and body["status"] == "running" and body["terminal"] is False
    assert body["text"].startswith(f"run:     {api.run.hid}") and "model:   mock-model 0.2 (score)" in body["text"]
    assert api.client.get(f"/api/v1/runs/{api.run.id}/status").json()["hid"] == api.run.hid   # the uuid names it too


def test_the_run_list_filters_by_status_and_model(api):
    assert api.run.hid in api.client.get("/api/v1/runs").json()["text"]
    assert api.run.hid in api.client.get("/api/v1/runs", params={"status": "running", "model": "mock-model"}).json()["text"]
    assert api.client.get("/api/v1/runs", params={"status": "failed", "model": "nothing-like-it"}).json() == {"text": "no runs"}


def test_result_returns_the_outputs_in_the_asked_format(api):
    csv = api.client.get(f"/api/v1/runs/{api.run.hid}/result", params={"format": "csv"}).json()
    assert csv["body"].splitlines()[0].startswith("id,") and "MKTAYIAK" in csv["body"] and csv["notes"] == []
    assert api.client.get(f"/api/v1/runs/{api.run.hid}/result", params={"format": "docx"}).status_code == 409


def test_runners_lists_text_and_the_snapshot_is_the_dashboards_data(api):
    assert api.client.get("/api/v1/runners").json() == {"text": "no runners"}
    snapshot = api.client.get("/api/v1/snapshot").json()
    assert {"runners", "hosts"} <= set(snapshot)


def test_unknown_runs_are_404_and_a_run_token_cannot_read_what_users_read(api):
    assert api.client.get("/api/v1/runs/RUN-999999/status").status_code == 404
    token = {"Authorization": f"Bearer {mint(api.run.id, ApiAuthConfig(secrets=('reads',)))}"}
    for path in (f"/api/v1/runs/{api.run.hid}/status", "/api/v1/runs", "/api/v1/runners", "/api/v1/snapshot"):
        assert api.client.get(path, headers=token).status_code == 403


def test_logs_are_read_from_storage_per_source_with_their_times(api, tmp_path, db_session):
    from protops_catalog.api import get_storage_backend
    from protops_storage.local import LocalStorage

    store = LocalStorage(str(tmp_path))
    api.run.log_uri = store.put(f"runs/{api.run.hid}/log.txt", b"2026-10-15 10:00:00,250 [runner] INFO x: started\nsecond\n")
    db_session.flush()
    api.client.app.dependency_overrides[get_storage_backend] = lambda: store

    body = api.client.get(f"/api/v1/runs/{api.run.hid}/logs").json()
    assert body["ended"] is False and set(body["sources"]) == {"runner"}
    assert [e["text"] for e in body["sources"]["runner"]] == ["[runner] INFO x: started", "second"]
    assert [e["time"] for e in body["sources"]["runner"]] == ["2026-10-15T10:00:00.250000"] * 2    # a line without a time keeps the last
    assert api.client.get(f"/api/v1/runs/{api.run.hid}/logs", params={"shard": 5}).status_code == 404
    assert api.client.get(f"/api/v1/runs/{api.run.hid}/logs", params={"model_only": "true"}).json()["sources"] == {}


def test_structure_file_returns_the_stored_pdb_and_404s_for_the_rest(api, tmp_path):
    from protops_catalog.api import get_storage_backend
    from protops_catalog.store import put_structure
    from protops_storage.local import LocalStorage

    storage = LocalStorage(str(tmp_path))
    structure = put_structure(api.session, storage, None, "ATOM fold\n", "pdb")
    api.session.flush()
    api.app.dependency_overrides[get_storage_backend] = lambda: storage
    body = api.client.get(f"/api/v1/structures/STR-{structure.handle}/file").json()
    assert body == {"hid": f"STR-{structure.handle}", "format": "pdb", "content": "ATOM fold\n"}
    assert api.client.get("/api/v1/structures/STR-99999/file").status_code == 404
    assert api.client.get(f"/api/v1/structures/{api.run.hid}/file").status_code == 404   # a run handle is not a structure
