"""The API's cancel / stop / shell-target routes for the CLI: the same words as the database path."""

from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session
from protops_config.config import ApiAuthConfig
from protops_db.runs import create_run, set_run_status
from protops_db.workloads import (claim_next_shard, create_shard, db_now, register_host, register_runner, roll_up_run,
                                  set_shard_status)
from protops_service.routers.runner import install_error_handlers
from protops_service.routers.runs import get_launcher_for, router, runners_router
from protops_service.tokens import get_auth_config, mint

pytestmark = pytest.mark.integration


class FakeLauncher:
    stopped: list = []

    def stop(self, ref):
        self.stopped.append(ref)
        return True


@pytest.fixture
def api(db_session):
    FakeLauncher.stopped = []
    app = FastAPI()
    app.include_router(router)
    app.include_router(runners_router)
    install_error_handlers(app)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_auth_config] = lambda: ApiAuthConfig(secrets=("control",))
    app.dependency_overrides[get_launcher_for] = lambda: (lambda name, **kw: FakeLauncher())
    return TestClient(app)


def started_run(db_session, launcher="local"):
    run = create_run(db_session, model_name="mock", model_version="1", task="score", params={}, model_image="img:1")
    shard = create_shard(db_session, run.id, shard_index=0)
    host = register_host(db_session, name="box", devices=[], launcher=launcher)
    runner = register_runner(db_session, host_id=host.id, run_id=run.id, launcher=launcher, launch_ref="rnr-container")
    claim_next_shard(db_session, runner.id)
    set_run_status(db_session, run.id, "running")
    db_session.flush()
    return run, shard, runner


def test_cancel_says_what_happened_and_refuses_a_run_that_is_over(api, db_session):
    run, _, _ = started_run(db_session)
    text = api.post(f"/api/v1/runs/{run.hid}/cancel").json()["text"]
    assert text == f"cancelling {run.hid} — the orchestrator stops at its next poll" and run.status == "cancelling"
    set_run_status(db_session, run.id, "cancelled")
    refused = api.post(f"/api/v1/runs/{run.hid}/cancel")
    assert refused.status_code == 409 and "already cancelled" in refused.json()["detail"]


def test_cancelling_a_run_nothing_started_cancels_it_at_once(api, db_session):
    run = create_run(db_session, model_name="mock", model_version="1", task="score", params={})
    create_shard(db_session, run.id, shard_index=0)
    assert api.post(f"/api/v1/runs/{run.hid}/cancel").json()["text"] == f"cancelled {run.hid} — it had not started"


def test_cancel_on_a_failed_run_ends_the_hold(api, db_session):
    run, shard, runner = started_run(db_session)
    set_shard_status(db_session, shard.id, "failed", error_summary="boom")
    roll_up_run(db_session, run.id)
    runner.holding_until = db_now(db_session) + timedelta(minutes=30)
    db_session.flush()
    text = api.post(f"/api/v1/runs/{run.hid}/cancel").json()["text"]
    assert text.startswith(f"{run.hid} is already failed; ended the hold of {runner.hid}") and runner.holding_until is None


def test_stop_drains_and_stop_now_has_the_launcher_stop_the_container(api, db_session):
    _, shard, runner = started_run(db_session)
    assert api.post(f"/api/v1/runners/{runner.hid}/stop").json()["text"].startswith(f"{runner.hid} draining")
    assert FakeLauncher.stopped == []
    text = api.post(f"/api/v1/runners/{runner.hid}/stop", params={"now": "true"}).json()["text"]
    assert text.startswith(f"{runner.hid} stopped; handed back {shard.hid}") and FakeLauncher.stopped == ["rnr-container"]
    assert api.post("/api/v1/runners/RNR-9999/stop").status_code == 404
    assert api.post(f"/api/v1/runners/{shard.hid}/stop").status_code == 404   # a shard handle is not a runner


def test_shell_target_names_the_container_and_why_there_is_none(api, db_session):
    run, shard, _ = started_run(db_session)
    body = api.get(f"/api/v1/runs/{run.hid}/shell-target", params={"this_host": "box"}).json()
    assert body == {"shard": shard.hid, "host": "box", "launcher": "local",
                    "container": f"protops-model-{run.hid}-{shard.hid}", "where": None}
    assert api.get(f"/api/v1/runs/{run.hid}/shell-target", params={"runner": "true", "this_host": "box"}).json()["container"] == "rnr-container"
    elsewhere = api.get(f"/api/v1/runs/{run.hid}/shell-target", params={"this_host": "my-laptop"})
    assert elsewhere.status_code == 409 and "not on this machine" in elsewhere.json()["detail"]
    assert api.get(f"/api/v1/runs/{run.hid}/shell-target", params={"shard": 3}).status_code == 409


def test_a_run_token_may_not_cancel_stop_or_look_for_a_shell(api, db_session):
    run, _, runner = started_run(db_session)
    token = {"Authorization": f"Bearer {mint(run.id, ApiAuthConfig(secrets=('control',)))}"}
    assert api.post(f"/api/v1/runs/{run.hid}/cancel", headers=token).status_code == 403
    assert api.post(f"/api/v1/runners/{runner.hid}/stop", headers=token).status_code == 403
    assert api.get(f"/api/v1/runs/{run.hid}/shell-target", headers=token).status_code == 403
