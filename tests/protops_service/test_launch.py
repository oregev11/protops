"""The API starts runners: token, flags, launcher, status. Real DB for runs and runners."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session
from protops_compute.image_registry import ImageInfo, Unchecked
from protops_config.config import ApiAuthConfig, LaunchConfig
from protops_db.runs import create_run
from protops_db.workloads import register_host, register_runner
from protops_launchers import LauncherError
from protops_service.routers.runner import install_error_handlers
from protops_service.registries import get_image_registry
from protops_service.routers.runs import get_launch_config, get_launcher_for, router
from protops_service.tokens import get_auth_config, verify

pytestmark = pytest.mark.integration

AUTH = ApiAuthConfig(secrets=("launch-secret",))
LAUNCH = LaunchConfig(launcher="local", runner_api_url="http://host.docker.internal:8000",
                      machine=(("RUNNER_GPUS", "0,1"), ("RUNNER_GPU_TYPE", "A10G")))


class FakeLauncher:
    name = "local"

    def __init__(self, fail=None, alive=True):
        self.started, self.fail, self._alive = [], fail, alive

    def start(self, run_hid, runner_args, env):
        if self.fail:
            raise LauncherError(self.fail)
        self.started.append((run_hid, runner_args, env))
        return "protops-runner-RUN-x-1"

    def alive(self, launch_ref):
        return self._alive

    def logs(self, launch_ref):
        return ["boot", "RUN-7 needs A100 GPUs; this machine has A10G"]


class FakeRegistry:
    """Knows `images` (reference -> ImageInfo); everything else is not there. `unchecked` makes it unable to tell."""

    def __init__(self):
        self.images, self.unchecked, self.asked = {}, False, []

    def lookup(self, ref):
        self.asked.append(ref)
        if self.unchecked:
            raise Unchecked("no docker")
        return self.images.get(ref)


@pytest.fixture
def api(db_session):
    run = create_run(db_session, model_name="m", model_version="1", task="score", params={})
    app, launcher, asked = FastAPI(), FakeLauncher(), []
    app.include_router(router)
    install_error_handlers(app)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_auth_config] = lambda: AUTH
    app.dependency_overrides[get_launch_config] = lambda: LAUNCH
    app.dependency_overrides[get_launcher_for] = lambda: (lambda name, **options: asked.append((name, options)) or launcher)
    registry = FakeRegistry()
    app.dependency_overrides[get_image_registry] = lambda: (registry, "r.io")
    return type("A", (), dict(client=TestClient(app), run=run, launcher=launcher, asked=asked, app=app, session=db_session,
                              registry=registry))


def start(api, args=None, **extra):
    return api.client.post(f"/api/v1/runs/{api.run.hid}/start", json={"runner_args": ["--run", api.run.hid] if args is None else args,
                                                                       "started_by": "alice", **extra})


def test_start_mints_a_token_for_this_run_and_gives_the_launcher_the_address_and_nothing_secret_besides(api):
    reply = start(api, ["--run", api.run.hid, "--n-parallel", "2", "--gpu", "A10G"])

    assert reply.status_code == 202 and reply.json() == {"launch_ref": "protops-runner-RUN-x-1", "launcher": "local",
                                                                  "start_timeout_s": None}
    [(run_hid, args, env)] = api.launcher.started
    assert (run_hid, args) == (api.run.hid, ["--run", api.run.hid, "--n-parallel", "2", "--gpu", "A10G"])
    assert verify(env["PROTOPS_API_TOKEN"], AUTH) == api.run.id
    assert env["PROTOPS_API_URL"] == "http://host.docker.internal:8000" and env["PROTOPS_USER"] == "alice"
    assert (env["RUNNER_GPUS"], env["RUNNER_GPU_TYPE"]) == ("0,1", "A10G")
    assert set(env) == {"PROTOPS_API_URL", "PROTOPS_API_TOKEN", "PROTOPS_USER", "RUNNER_GPUS", "RUNNER_GPU_TYPE"}
    assert api.asked == [("local", {"target": None, "gpu": None})]


def test_the_flags_must_be_the_runners_own_and_name_this_run(api):
    for bad in (["--run", api.run.hid, "--rm", "-v", "/:/host"], ["--run", "RUN-999999"], [], ["--n-parallel", "2"]):
        refused = start(api, bad)
        assert refused.status_code == 409, bad
    assert api.launcher.started == []
    assert start(api, ["--run", str(api.run.id), "--shard", "1"]).status_code == 202      # the uuid names it too


@pytest.mark.parametrize("status, refused", [("succeeded", True), ("cancelled", True), ("failed", False), ("queued", False)])
def test_a_finished_run_has_nothing_to_start_but_a_failed_one_can_be_restarted(api, status, refused):
    from protops_db.runs import set_run_status
    set_run_status(api.session, api.run.id, status)
    reply = start(api)
    assert (reply.status_code == 409) is refused
    if refused:
        assert f"already {status}" in reply.json()["detail"] and "run reproduce" in reply.json()["detail"] and api.launcher.started == []


def test_a_run_token_cannot_start_a_runner(api):
    token = api.client.post(f"/api/v1/runs/{api.run.hid}/runner-token").json()["token"]
    refused = api.client.post(f"/api/v1/runs/{api.run.hid}/start", headers={"Authorization": f"Bearer {token}"},
                              json={"runner_args": ["--run", api.run.hid]})
    assert refused.status_code == 403 and api.launcher.started == []


@pytest.mark.parametrize("override, text", [
    (lambda api: api.app.dependency_overrides.__setitem__(get_launch_config, lambda: LaunchConfig()), "PROTOPS_RUNNER_API_URL"),
    (lambda api: api.app.dependency_overrides.__setitem__(get_auth_config, lambda: ApiAuthConfig()), "PROTOPS_TOKEN_SECRET"),
    (lambda api: setattr(api.launcher, "fail", "docker is not running"), "docker is not running"),
])
def test_a_missing_setting_or_a_failed_launch_is_a_503_that_says_what_to_fix(api, override, text):
    override(api)
    refused = start(api)
    assert refused.status_code == 503 and text in refused.json()["detail"]


def test_an_unknown_run_is_a_404(api):
    assert api.client.post("/api/v1/runs/RUN-999999/start", json={"runner_args": ["--run", "RUN-999999"]}).status_code == 404


def test_launch_status_shows_the_logs_until_a_runner_registers_then_the_runners(api):
    ref = "protops-runner-RUN-x-1"
    before = api.client.get(f"/api/v1/runs/{api.run.hid}/launch", params={"launch_ref": ref}).json()
    assert before["alive"] and before["runners"] == [] and before["logs"][-1].startswith("RUN-7 needs A100")

    host = register_host(api.session, name="alice-laptop", devices=[])
    register_runner(api.session, host_id=host.id, run_id=api.run.id, launcher="local", launch_ref=ref)
    child = register_runner(api.session, host_id=host.id, run_id=api.run.id, launcher="local", launch_ref=ref)
    after = api.client.get(f"/api/v1/runs/{api.run.hid}/launch", params={"launch_ref": ref}).json()
    assert [r["hid"] for r in after["runners"]][1] == child.hid and after["logs"] == []   # parent first, no logs needed


def test_launch_status_says_when_the_container_is_gone(api):
    api.launcher._alive = False
    assert api.client.get(f"/api/v1/runs/{api.run.hid}/launch", params={"launch_ref": "x"}).json()["alive"] is False


def test_a_launcher_that_rents_machines_is_held_to_the_cost_guards_and_always_gets_a_lifetime(api):
    api.launcher.rents_machines = True
    api.app.dependency_overrides[get_launch_config] = lambda: LaunchConfig(
        launcher="fakecloud", runner_api_url="http://api:8000", max_nodes=2, max_lifetime="2h")

    refused = start(api, ["--run", api.run.hid, "--n-parallel", "3"])
    assert refused.status_code == 409 and "PROTOPS_MAX_NODES allows 2" in refused.json()["detail"]
    assert api.launcher.started == []                                  # nothing was rented

    assert start(api, ["--run", api.run.hid, "--n-parallel", "2"]).status_code == 202
    [(_, args, _)] = api.launcher.started
    assert args == ["--run", api.run.hid, "--n-parallel", "2", "--max-lifetime", "7200s"]

    assert start(api, ["--run", api.run.hid, "--hold-on-failure", "9h"]).status_code == 202   # a long hold is cut to the lifetime
    assert api.launcher.started[-1][1] == ["--run", api.run.hid, "--hold-on-failure", "7200s", "--max-lifetime", "7200s"]


def test_a_launcher_that_does_not_rent_is_not_guarded(api):
    assert start(api, ["--run", api.run.hid, "--n-parallel", "9"]).status_code == 202
    assert "--max-lifetime" not in api.launcher.started[0][1]


def test_run_cancel_also_stops_what_a_renting_launcher_started_and_says_so():
    """The line `run cancel` prints says how many rented jobs it stopped, and a launcher that rents nothing adds none."""
    from types import SimpleNamespace

    from protops_launchers import LauncherError
    from protops_service.launch import stop_run_launches

    run, launch = SimpleNamespace(hid="RUN-9", gpu="T4"), SimpleNamespace(launcher="skypilot", ssh_target=None)

    class Renting:
        def stop_run(self, hid):
            return 2

    assert stop_run_launches(run, launch, lambda name, **kw: Renting()).startswith("; stopped 2 rented job(s).")
    assert stop_run_launches(run, launch, lambda name, **kw: SimpleNamespace()) == ""   # `local`, `ssh`: nothing rented

    def broken(name, **kw):
        raise LauncherError("SkyPilot is not installed")

    assert "could NOT check for rented machines" in stop_run_launches(run, launch, broken)


def test_a_renting_launcher_refuses_a_model_image_no_vm_could_pull_and_rents_nothing(api):
    api.launcher.rents_machines = True
    api.app.dependency_overrides[get_launch_config] = lambda: LaunchConfig(launcher="fakecloud", runner_api_url="http://api:8000")
    api.run.model_image = "protops-model-esm2@sha256:ab"

    refused = start(api)
    assert refused.status_code == 409 and "not in a registry" in refused.json()["detail"] and "protops images push" in refused.json()["detail"]
    assert api.launcher.started == []

    ecr = "123456789012.dkr.ecr.us-east-2.amazonaws.com/protops-model-esm2@sha256:ab"
    api.run.model_image, api.run.model_image_pinned = ecr, True
    api.registry.images[ecr] = ImageInfo(ecr)
    assert start(api).status_code == 202


def test_a_launcher_that_does_not_rent_takes_a_local_image(api):
    api.run.model_image, api.run.model_image_pinned = "protops-model-esm2@sha256:ab", True
    api.registry.images["protops-model-esm2@sha256:ab"] = ImageInfo("protops-model-esm2@sha256:ab")
    assert start(api).status_code == 202


# ---- the model image must exist, and is pinned once at start ----------------------------

TAGGED, PINNED = "r.io/protops-model-mock-model:latest", "r.io/protops-model-mock-model@sha256:" + "7" * 64


def test_a_missing_model_image_is_an_error_on_every_launcher_and_nothing_starts(api):
    api.run.model_image = TAGGED
    refused = start(api)
    assert refused.status_code == 409 and "is not there" in refused.json()["detail"] and "protops images push" in refused.json()["detail"]
    assert api.launcher.started == [] and api.run.model_image_pinned is False


def test_an_unpinned_model_image_is_pinned_with_its_digest_and_commit_at_start(api):
    api.run.model_image = TAGGED
    api.registry.images[TAGGED] = ImageInfo(PINNED, "8190f80b3c1d", False)
    assert start(api).status_code == 202
    api.session.refresh(api.run)
    assert (api.run.model_image, api.run.model_image_pinned, api.run.build_record) == (
        PINNED, True, {"git_sha": "8190f80b3c1d", "dirty": False})


def test_a_second_start_keeps_the_first_pin_even_when_the_tag_moved(api):
    api.run.model_image = TAGGED
    api.registry.images[TAGGED] = ImageInfo(PINNED)
    start(api)
    api.registry.images[TAGGED] = ImageInfo("r.io/protops-model-mock-model@sha256:" + "9" * 64)
    api.registry.images[PINNED] = ImageInfo(PINNED)
    assert start(api).status_code == 202
    api.session.refresh(api.run)
    assert api.run.model_image == PINNED and api.registry.asked[-1] == PINNED   # the exact digest is what was checked


def test_a_pinned_digest_that_expired_is_an_error_that_says_so(api):
    api.run.model_image, api.run.model_image_pinned = PINNED, True
    refused = start(api)
    assert refused.status_code == 409 and "that exact image is gone" in refused.json()["detail"]


def test_a_registry_that_cannot_answer_refuses_an_unpinned_image_but_trusts_a_pinned_one(api):
    api.registry.unchecked = True
    api.run.model_image = TAGGED
    assert start(api).status_code == 409
    api.run.model_image, api.run.model_image_pinned = PINNED, True
    assert start(api).status_code == 202


def test_an_exact_digest_that_is_there_records_the_build_commit_when_the_run_has_none(api):
    api.run.model_image, api.run.model_image_pinned = PINNED, True
    api.registry.images[PINNED] = ImageInfo(PINNED, "8190f80b3c1d", False)
    assert start(api).status_code == 202
    api.session.refresh(api.run)
    assert api.run.build_record == {"git_sha": "8190f80b3c1d", "dirty": False}


# ---- A --spot start that may wait for capacity, with a deadline the API enforces -----------------------

from datetime import datetime, timedelta, timezone  # noqa: E402

from protops_db.models import Run  # noqa: E402
from protops_launchers.spotprice import PriceUnavailable, SpotPreview  # noqa: E402
from protops_service.launch import cancel_overdue_spot_wait, split_spot_wait  # noqa: E402
from protops_service.routers.runs import get_spot_prices_for  # noqa: E402


@pytest.fixture
def renting(api):
    """The API's launcher rents machines (like skypilot) and can say what the run's GPU is and where."""
    api.launcher.rents_machines, api.launcher.infra = True, "aws/us-east-1"
    api.launcher.accelerators = lambda: ("T4:1", "T4")
    api.launcher.stopped = []
    api.launcher.stop_run = lambda hid: api.launcher.stopped.append(hid) or 1
    api.app.dependency_overrides[get_launch_config] = lambda: LaunchConfig(
        launcher="fakecloud", runner_api_url="http://api:8000", max_lifetime="2h")
    return api


def test_split_spot_wait_takes_the_flag_out_and_says_how_long():
    assert split_spot_wait(["--run", "RUN-9", "--spot"]) == (["--run", "RUN-9", "--spot"], None)
    assert split_spot_wait(["--run", "RUN-9", "--spot-wait=90m", "--spot"]) == (["--run", "RUN-9", "--spot"], 5400.0)
    with pytest.raises(Exception, match="--spot-wait"):
        split_spot_wait(["--spot-wait", "a while"])


def test_a_spot_wait_start_records_the_deadline_and_hands_the_runner_a_start_by(renting, db_session):
    before = datetime.now(timezone.utc)

    reply = start(renting, ["--run", renting.run.hid, "--spot", "--spot-wait", "12h"])

    assert reply.status_code == 202 and reply.json()["start_timeout_s"] == 12 * 3600   # the CLI waits as long
    [(_, args, _)] = renting.launcher.started
    assert "--spot-wait" not in args and "--spot" in args
    deadline = datetime.fromisoformat(args[args.index("--start-by") + 1])
    assert timedelta(hours=11, minutes=59) < deadline - before < timedelta(hours=12, minutes=1)
    db_session.refresh(renting.run)
    assert renting.run.spot_wait_until == deadline


def test_a_later_start_without_spot_wait_drops_the_old_deadline(renting, db_session):
    start(renting, ["--run", renting.run.hid, "--spot", "--spot-wait", "12h"])
    db_session.refresh(renting.run)
    assert renting.run.spot_wait_until is not None

    start(renting, ["--run", renting.run.hid, "--spot"])   # the sweep must not cancel this start at the old deadline

    db_session.refresh(renting.run)
    assert renting.run.spot_wait_until is None


@pytest.mark.parametrize("args, launcher_rents", [(["--spot-wait", "1h"], True), (["--spot", "--spot-wait", "1h"], False)])
def test_spot_wait_needs_spot_and_a_renting_launcher_and_starts_nothing(renting, args, launcher_rents):
    renting.launcher.rents_machines = launcher_rents

    refused = start(renting, ["--run", renting.run.hid, *args])

    assert refused.status_code == 409 and "--spot-wait needs --spot" in refused.json()["detail"]
    assert renting.launcher.started == []


def test_an_overdue_wait_is_cancelled_by_the_next_request_that_touches_the_run(renting, db_session):
    start(renting, ["--run", renting.run.hid, "--spot", "--spot-wait", "1h"])
    renting.run.spot_wait_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()

    status = renting.client.get(f"/api/v1/runs/{renting.run.hid}/status").json()

    assert renting.launcher.stopped == [renting.run.hid]                   # SkyPilot's jobs, and so its controller VM, end
    assert "no spot capacity by" in status["text"] and "the wait was cancelled" in status["text"]
    db_session.refresh(renting.run)
    assert renting.run.spot_wait_until is None
    renting.client.get(f"/api/v1/runs/{renting.run.hid}/status")
    assert renting.launcher.stopped == [renting.run.hid]                   # said and done once


def test_a_failed_cancel_keeps_the_deadline_so_the_next_request_tries_again(renting, db_session):
    """The deadline is the guarantee that a wait stops billing: it is cleared only once the stop worked."""
    start(renting, ["--run", renting.run.hid, "--spot", "--spot-wait", "1h"])
    renting.run.spot_wait_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()
    renting.launcher.stop_run = lambda hid: (_ for _ in ()).throw(LauncherError("SkyPilot is not reachable"))

    first = renting.client.get(f"/api/v1/runs/{renting.run.hid}/status").json()["text"]

    assert "could NOT be cancelled (SkyPilot is not reachable)" in first and "tried again" in first
    assert db_session.get(Run, renting.run.id).spot_wait_until is not None
    renting.launcher.stop_run = lambda hid: renting.launcher.stopped.append(hid) or 1

    second = renting.client.get(f"/api/v1/runs/{renting.run.hid}/status").json()["text"]

    assert "the wait was cancelled" in second and renting.launcher.stopped == [renting.run.hid]
    assert db_session.get(Run, renting.run.id).spot_wait_until is None


def test_a_wait_still_inside_its_deadline_is_left_alone_and_status_shows_it(renting, db_session):
    start(renting, ["--run", renting.run.hid, "--spot", "--spot-wait", "1h"])

    text = renting.client.get(f"/api/v1/runs/{renting.run.hid}/status").json()["text"]

    assert renting.launcher.stopped == [] and "waiting for spot capacity until" in text
    assert cancel_overdue_spot_wait(db_session, renting.run, LAUNCH, lambda *a, **k: renting.launcher) == ""


def test_a_skypilot_runner_registering_ends_the_wait_but_a_manual_one_does_not(renting, db_session):
    import uuid

    from protops_service.runner_service import RunnerService
    from protops_wire.dto import RegisterReq

    start(renting, ["--run", renting.run.hid, "--spot", "--spot-wait", "1h"])
    host = register_host(db_session, name="h", devices=["0"], gpu_type="T4")
    service = RunnerService(lambda: db_session, renting.run.id)

    def register(launcher):
        service.register_runner(RegisterReq(runner_id=uuid.uuid4(), host_id=host.id, parent_id=None, started_by="alice",
                                            git_sha=None, launcher=launcher, launch_ref=None))
        return db_session.get(Run, run_id).spot_wait_until   # the service closes the session it is given

    run_id = renting.run.id
    assert register("local") is not None
    assert register("skypilot") is None


class FakeSpotPrices:
    def __init__(self, error=None):
        self.error, self.asked = error, []

    def __call__(self, infra):
        self.asked.append(infra)
        return self

    def preview(self, accelerators):
        self.asked.append(accelerators)
        if self.error:
            raise self.error
        return SpotPreview("g4dn.xlarge", "us-east-1", {"us-east-1a": 0.16}, 0.526, 4, 0.0)


def test_spot_prices_preview_uses_the_runs_gpu_and_the_lifetime_and_rents_nothing(renting):
    prices = FakeSpotPrices()
    renting.app.dependency_overrides[get_spot_prices_for] = lambda: prices

    reply = renting.client.get(f"/api/v1/runs/{renting.run.hid}/spot-prices", params={"max_lifetime": "4h"})

    assert reply.status_code == 200 and prices.asked == ["aws/us-east-1", "T4:1"]
    assert "one VM for 4h" in reply.json()["text"] and "TOO LOW" in reply.json()["text"]
    assert renting.launcher.started == []


def test_spot_prices_say_why_there_is_no_preview(renting):
    renting.app.dependency_overrides[get_spot_prices_for] = lambda: FakeSpotPrices(PriceUnavailable("no preview for A100:4"))
    assert "no preview for A100:4" in renting.client.get(f"/api/v1/runs/{renting.run.hid}/spot-prices").json()["detail"]

    renting.launcher.rents_machines = False
    refused = renting.client.get(f"/api/v1/runs/{renting.run.hid}/spot-prices")
    assert refused.status_code == 409 and "rents nothing" in refused.json()["detail"]


def test_a_start_over_the_concurrency_limit_is_a_429_with_retry_after_and_rents_nothing(api):
    api.launcher.rents_machines = True
    api.app.dependency_overrides[get_launch_config] = lambda: LaunchConfig(
        launcher="fakecloud", runner_api_url="http://api:8000", max_concurrent_starts=1)
    inside = {}

    def slow_start(run_hid, runner_args, env):   # while the first start is in flight, a second one arrives
        inside["second"] = start(api)
        return "protops-runner-RUN-x-1"
    api.launcher.start = slow_start
    api.app.dependency_overrides[get_launcher_for] = lambda: (lambda name, **options: api.launcher)

    assert start(api).status_code == 202
    second = inside["second"]
    assert second.status_code == 429 and second.headers["Retry-After"] == "30"
    assert "PROTOPS_MAX_CONCURRENT_STARTS=1" in second.json()["detail"]
    assert start(api).status_code == 202   # the slot is free again


def test_a_launcher_that_does_not_rent_is_never_throttled(api):
    api.app.dependency_overrides[get_launch_config] = lambda: LaunchConfig(
        launcher="local", runner_api_url="http://api:8000", max_concurrent_starts=0)
    assert start(api).status_code == 202
