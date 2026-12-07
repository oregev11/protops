"""The Workloads page's "Clear": finished runs leave the page's table, nothing else changes."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session
from protops_config.config import ApiAuthConfig
from protops_dashboard.query import snapshot
from protops_db.runs import create_run, set_run_status
from protops_db.workloads import create_shard, set_shard_status
from protops_service.routers.runner import install_error_handlers
from protops_service.routers.runs import router, runners_router
from protops_service.tokens import get_auth_config, mint

pytestmark = pytest.mark.integration


@pytest.fixture
def api(db_session):
    app = FastAPI()
    app.include_router(router)
    app.include_router(runners_router)
    install_error_handlers(app)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_auth_config] = lambda: ApiAuthConfig(secrets=("control",))
    return TestClient(app)


def make_run(db_session, status):
    run = create_run(db_session, model_name="mock", model_version="1", task="score", params={})
    shard = create_shard(db_session, run.id, shard_index=0)   # the snapshot lists an unfinished run through its shards
    if status != "queued":
        set_shard_status(db_session, shard.id, status)
        set_run_status(db_session, run.id, status)
    db_session.flush()
    return run


def shown(db_session):
    return {r["hid"] for r in snapshot(db_session)["runs"]}


def test_clearing_one_finished_run_hides_it_from_the_snapshot_only(api, db_session):
    done, other = make_run(db_session, "succeeded"), make_run(db_session, "failed")
    assert api.post(f"/api/v1/runs/{done.hid}/clear").json() == {"cleared": 1}
    assert shown(db_session) == {other.hid}
    assert done.status == "succeeded" and api.get(f"/api/v1/runs/{done.hid}/status").status_code == 200   # still there


def test_clear_all_hides_every_finished_run_and_keeps_the_unfinished(api, db_session):
    finished = [make_run(db_session, s) for s in ("succeeded", "failed", "cancelled")]
    queued = make_run(db_session, "queued")
    assert api.post("/api/v1/runs/clear").json() == {"cleared": 3}
    assert shown(db_session) == {queued.hid}
    assert api.post("/api/v1/runs/clear").json() == {"cleared": 0}   # nothing left to clear
    for run in (*finished, queued):
        db_session.refresh(run)   # the bulk UPDATE bypasses the loaded objects
    assert all(r.cleared_at is not None for r in finished) and queued.cleared_at is None


def test_an_unfinished_run_cannot_be_cleared(api, db_session):
    queued = make_run(db_session, "queued")
    refused = api.post(f"/api/v1/runs/{queued.hid}/clear")
    assert refused.status_code == 409 and "only a finished run" in refused.json()["detail"]
    assert api.post("/api/v1/runs/RUN-99999/clear").status_code == 404


def test_a_run_token_cannot_clear(api, db_session):
    run = make_run(db_session, "succeeded")
    token = mint(run.id, ApiAuthConfig(secrets=("control",)))
    assert api.post("/api/v1/runs/clear", headers={"Authorization": f"Bearer {token}"}).status_code == 403
