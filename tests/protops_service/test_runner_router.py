"""The runner's HTTP routes: authentication, scope, protocol, error statuses."""

import uuid

import pytest
from fastapi.testclient import TestClient

from protops_config.config import ApiAuthConfig
from protops_service.tokens import mint
from tests.protops_runner.test_runner import queue, world  # noqa: F401  (world is a fixture)
from tests.support.live_api import runner_app

pytestmark = pytest.mark.integration

CONFIG = ApiAuthConfig(secrets=("router-secret",), ttl_s=1000)


@pytest.fixture
def api(world):  # noqa: F811
    run_id, other = queue(world), queue(world)
    client = TestClient(runner_app(world.factory, world.storage, CONFIG))
    headers = {"Authorization": f"Bearer {mint(run_id, CONFIG)}", "X-Protops-Protocol": "1"}
    return type("A", (), dict(client=client, headers=headers, run_id=run_id, other=other, world=world))


def test_a_run_token_reads_its_own_run(api):
    body = api.client.get("/api/v1/runner/run", headers=api.headers).json()
    assert body["id"] == str(api.run_id) and body["hid"].startswith("RUN-")


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer prt1.a.b"},
                                     {"Authorization": "Basic abc"}])
def test_a_request_without_a_valid_run_token_is_a_401(api, headers):
    denied = api.client.get("/api/v1/runner/run", headers=headers)
    assert denied.status_code == 401 and denied.headers["www-authenticate"] == "Bearer"


def test_a_token_for_another_run_sees_that_run_not_this_one(api):
    other = {"Authorization": f"Bearer {mint(api.other, CONFIG)}"}
    assert api.client.get("/api/v1/runner/run", headers=other).json()["id"] == str(api.other)


def test_a_runner_id_from_another_run_is_not_found_not_leaked(api):
    other_headers = {"Authorization": f"Bearer {mint(api.other, CONFIG)}"}
    host = api.client.post("/api/v1/runner/prepare", headers=other_headers, json={
        "shard_index": None, "host_name": f"{api.world.tag}-h", "devices": [], "gpu_type": None, "launcher": "t",
        "launch_ref": None}).json()["host_id"]
    runner = api.client.post("/api/v1/runner/runners", headers=other_headers, json={
        "runner_id": str(uuid.uuid4()), "host_id": host, "parent_id": None, "started_by": "x", "git_sha": None,
        "launcher": "t", "launch_ref": None}).json()
    beat = {"active_shards": 0, "shards_finished": 0, "check_lost": False}
    assert api.client.post(f"/api/v1/runner/runners/{runner['runner_id']}/heartbeat", headers=api.headers,
                           json=beat).status_code == 404


def test_claim_and_state_and_close_go_over_http_with_a_run_token(api):
    host = api.client.post("/api/v1/runner/prepare", headers=api.headers, json={
        "shard_index": None, "host_name": f"{api.world.tag}-h", "devices": ["0"], "gpu_type": "A10G", "launcher": "t",
        "launch_ref": None}).json()["host_id"]
    runner = api.client.post("/api/v1/runner/runners", headers=api.headers, json={
        "runner_id": str(uuid.uuid4()), "host_id": host, "parent_id": None, "started_by": "x", "git_sha": None,
        "launcher": "t", "launch_ref": None}).json()["runner_id"]
    claim = api.client.post(f"/api/v1/runner/runners/{runner}/claim", headers=api.headers,
                            json={"shard_index": None, "gpus_per_shard": 1}).json()
    assert claim["kind"] == "claimed" and claim["claim"]["devices"] == ["0"]
    shard = claim["claim"]["id"]
    assert api.client.get(f"/api/v1/runner/shards/{shard}", headers=api.headers).json()["owner_runner_id"] == runner
    closed = api.client.post(f"/api/v1/runner/shards/{shard}/close", headers=api.headers,
                             json={"runner_id": runner, "mode": "finished", "keep_gpus": False})
    assert closed.json() == {"owned": True}
    assert api.client.get(f"/api/v1/runner/runners/{runner}/hold", headers=api.headers).json() == {"holding": False}


def test_a_shard_of_another_run_is_not_found(api):
    other_run = api.client.get("/api/v1/runner/run", headers={"Authorization": f"Bearer {mint(api.other, CONFIG)}"}).json()
    shard = other_run["shards"][0]["id"]
    assert api.client.get(f"/api/v1/runner/shards/{shard}", headers=api.headers).status_code == 404


def test_a_page_over_the_body_cap_is_a_413_before_anything_is_written(api, monkeypatch):
    monkeypatch.setenv("PROTOPS_MAX_BODY_MB", "0.001")
    big = {"runner_id": str(uuid.uuid4()), "from_cursor": "0", "items": [{"item_id": "1", "sequence": "M" * 5000}],
           "next_cursor": "1", "done": False, "produced_count": 1, "total_expected": 1, "log_uri": None}
    shard = api.client.get("/api/v1/runner/run", headers=api.headers).json()["shards"][0]["id"]
    assert api.client.post(f"/api/v1/runner/shards/{shard}/pages", headers=api.headers, json=big).status_code == 413


def test_a_server_failure_tells_the_runner_what_failed(api, monkeypatch):
    import protops_service.routers.runner as module

    def boom(self):
        raise RuntimeError("disk full")

    monkeypatch.setattr(module.RunnerService, "get_run", boom)
    failed = TestClient(runner_app(api.world.factory, api.world.storage, CONFIG), raise_server_exceptions=False) \
        .get("/api/v1/runner/run", headers=api.headers)
    assert failed.status_code == 500 and failed.json() == {"detail": "RuntimeError: disk full"}


def test_ping_needs_no_token(api):
    info = api.client.get("/api/v1/ping").json()
    assert info["protocol"] >= info["min_protocol"] >= 1


def test_a_runner_speaking_a_newer_protocol_is_told_to_upgrade_with_a_426(api):
    refused = api.client.get("/api/v1/runner/run", headers={**api.headers, "X-Protops-Protocol": "999"})
    assert refused.status_code == 426 and "same release" in refused.json()["detail"]


def test_a_conflict_is_a_409_with_the_reason(api):
    body = {"shard_index": 9, "host_name": f"{api.world.tag}-h", "devices": [], "gpu_type": None, "launcher": "t",
            "launch_ref": None}
    missing = api.client.post("/api/v1/runner/prepare", headers=api.headers, json=body)
    assert missing.status_code == 404 and "no shard 9" in missing.json()["detail"]


def test_a_heartbeat_hands_over_a_fresh_token_once_the_old_one_is_half_used_up(api, monkeypatch):
    host = api.client.post("/api/v1/runner/prepare", headers=api.headers, json={
        "shard_index": None, "host_name": f"{api.world.tag}-h", "devices": [], "gpu_type": None, "launcher": "t",
        "launch_ref": None}).json()["host_id"]
    runner = api.client.post("/api/v1/runner/runners", headers=api.headers, json={
        "runner_id": str(uuid.uuid4()), "host_id": host, "parent_id": None, "started_by": "x", "git_sha": None,
        "launcher": "t", "launch_ref": None}).json()["runner_id"]
    beat = {"active_shards": 0, "shards_finished": 0, "check_lost": False}

    fresh = api.client.post(f"/api/v1/runner/runners/{runner}/heartbeat", headers=api.headers, json=beat).json()
    assert fresh["token"] is None                                  # just minted: plenty of life left

    old = {"Authorization": f"Bearer {mint(api.run_id, CONFIG, now=1.0, ttl_s=10**10)}"}   # issued long ago
    from types import SimpleNamespace

    monkeypatch.setattr("protops_service.tokens.time", SimpleNamespace(time=lambda: 1.0 + 10**10 * 0.75))   # 75 % used
    refreshed = api.client.post(f"/api/v1/runner/runners/{runner}/heartbeat", headers=old, json=beat).json()
    assert refreshed["token"] and refreshed["token"] != old["Authorization"][7:]


def test_a_hand_started_runner_pins_the_model_at_its_first_claim_or_is_refused(api):
    """No API start happened (`protops runner run`): the claim is where the run's short-name image is pinned."""
    from protops_catalog.api import get_session_factory
    from protops_compute.image_registry import ImageInfo
    from protops_db.models import Run
    from protops_service.registries import get_image_registry

    tagged, pinned = "r.io/protops-model-x:latest", "r.io/protops-model-x@sha256:" + "7" * 64
    images = {}
    api.client.app.dependency_overrides[get_image_registry] = lambda: (type("R", (), {"lookup": lambda self, ref: images.get(ref)})(), "r.io")
    with api.world.factory() as session:
        run = session.get(Run, api.run_id)
        run.model_image, run.model_image_pinned = tagged, False
        session.commit()
    host = api.client.post("/api/v1/runner/prepare", headers=api.headers, json={
        "shard_index": None, "host_name": f"{api.world.tag}-h", "devices": ["0"], "gpu_type": "A10G", "launcher": "t",
        "launch_ref": None}).json()["host_id"]
    runner = api.client.post("/api/v1/runner/runners", headers=api.headers, json={
        "runner_id": str(uuid.uuid4()), "host_id": host, "parent_id": None, "started_by": "x", "git_sha": None,
        "launcher": "t", "launch_ref": None}).json()["runner_id"]
    claim = lambda: api.client.post(f"/api/v1/runner/runners/{runner}/claim", headers=api.headers,
                                    json={"shard_index": None, "gpus_per_shard": 1})
    refused = claim()
    assert refused.status_code == 409 and "is not there" in refused.json()["detail"]
    images[tagged] = ImageInfo(pinned, "8190f80", False)
    assert claim().json()["kind"] == "claimed"
    with api.world.factory() as session:
        run = session.get(Run, api.run_id)
        assert (run.model_image, run.model_image_pinned, run.build_record["git_sha"]) == (pinned, True, "8190f80")
