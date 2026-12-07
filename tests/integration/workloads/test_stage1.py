"""Stage 1 (laptop) promises, end to end: real Postgres, real Docker,
runner containers from the local launcher, the mock model as their sibling. Slow by nature: the
lid-close and takeover scenarios wait out the 30 s heartbeat timeout.

    DATABASE_URL=… pipenv run pytest tests/integration/workloads -q     # builds protops:latest + the mock
"""

import io
import threading
import time

import pytest

from protops_cli.main import Context, main
from protops_db.workloads import RUNNER_ALIVE_S
from protops_launchers import LauncherError

from .conftest import MODEL_IMAGE, docker

pytestmark = [pytest.mark.integration]


def every_score_once(items: int = 6) -> list[tuple[str, str]]:
    return sorted((str(n), metric) for n in range(1, items + 1) for metric in ("hydrophobic_fraction", "length"))


def until(condition, timeout: float = 90, what: str = "condition"):
    deadline = time.monotonic() + timeout
    while not (value := condition()):
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.5)
    return value


def started(world, run_id) -> bool:
    """The run is running and has written at least one page."""
    run = world.run(run_id)
    return run.status == "running" and run.processed_count >= 1


def test_1_lid_closed_mid_run_stops_and_a_new_runner_finishes_it_exactly_once(world):
    """Laptop lid closed: runner + model freeze past the heartbeat timeout. On wake the old
    runner sees it lost its claim and exits; a new runner finishes the run, every item once."""
    run_id = world.queue(delay_s=4, items=6)
    first = world.start_runner(run_id)
    until(lambda: started(world, run_id), what="the first page")
    [model] = world.model_containers()

    docker("pause", first, model)                        # the lid closes
    time.sleep(RUNNER_ALIVE_S + 8)
    assert world.run(run_id).status == "running"         # interrupted, not failed
    docker("unpause", first, model)                      # the lid opens

    assert world.runner_done(first).exit_reason == "lost_claim"
    second = world.start_runner(run_id)                  # anyone resumes it, on any machine
    assert world.wait(run_id, "succeeded", "failed").status == "succeeded"
    assert sorted(world.scores(run_id)) == every_score_once()
    world.runner_done(second)
    assert world.claims(run_id)[-1] == (world.runner(second).hid, "finished")


def test_2_a_killed_runner_is_taken_over_and_its_model_adopted(world):
    """Runner process crashes: the model (a sibling) lives on; a new runner adopts it and
    resumes from the shard's cursor: nothing written twice, nothing lost."""
    run_id = world.queue(delay_s=3, items=6)
    first = world.start_runner(run_id)
    until(lambda: started(world, run_id), what="the first page")
    [model] = world.model_containers()

    docker("kill", first)                                # the runner dies; its model keeps running
    time.sleep(RUNNER_ALIVE_S + 3)                       # its claim goes stale
    second = world.start_runner(run_id)

    assert world.wait(run_id, "succeeded", "failed").status == "succeeded"
    assert sorted(world.scores(run_id)) == every_score_once()
    world.runner_done(second)
    assert world.claims(run_id) == [(world.runner(first).hid, "taken_over"), (world.runner(second).hid, "finished")]
    assert model not in world.model_containers()         # adopted, then torn down at the end


def test_3_n_parallel_runs_two_shards_at_once(world):
    """`--n-parallel 2` on a 4-shard run: two child runners, two models at once, every shard once.
    Two 3 s items per shard keep the two models up together long enough to see."""
    run_id = world.queue(delay_s=3, shards=4, items=8)
    seen, done = [], threading.Event()

    def watch():   # what Docker itself says is running, every 0.3 s
        while not done.is_set():
            seen.append(len(world.model_containers()))
            time.sleep(0.3)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    parent = world.start_runner(run_id, "--n-parallel", "2")
    try:
        assert world.wait(run_id, "succeeded", "failed").status == "succeeded"
    finally:
        done.set()
        watcher.join()

    assert max(seen) == 2                                 # two shards really ran at the same time
    assert sorted(world.scores(run_id)) == every_score_once(8)
    assert world.runner_done(parent).exit_reason == "done"
    rows = world.runners(parent)
    assert len(rows) == 3 and sum(r.parent_id == rows[0].id for r in rows) == 2   # a parent + 2 children


def test_4_a_failed_shard_fails_the_run_and_shard_reruns_it(world):
    """Kill shard 0's model: that shard fails, shard 1 still finishes, the run is failed;
    `runner run --shard 0` restarts shard 0 (its partial outputs redone) and the run succeeds."""
    run_id = world.queue(delay_s=2, shards=2, items=4)
    world.start_runner(run_id)
    until(lambda: started(world, run_id), what="shard 0's first page")
    [model] = world.model_containers()
    docker("kill", model)                                 # shard 0's model crashes

    run = world.wait(run_id, "failed", "succeeded", timeout=240)
    assert run.status == "failed" and [s.status for s in run.shards] == ["failed", "succeeded"]
    world.start_runner(run_id, "--shard", "0")

    assert world.wait(run_id, "succeeded", "failed").status == "succeeded"
    assert sorted(world.scores(run_id)) == every_score_once(4)


def test_5_a_gpu_mismatch_needs_force_and_force_cant_create_a_gpu(world):
    """--gpu other than the run's is refused without --force; with it, a GPU this machine
    doesn't have is still refused. The runner container exits and its reason is shown at once."""
    run_id = world.queue()
    with pytest.raises(LauncherError, match="exited before registering(.|\n)*pass --force"):
        world.start_runner(run_id, "--gpu", "A10G")
    with pytest.raises(LauncherError, match="needs 1 GPU"):
        world.start_runner(run_id, "--gpu", "A10G", "--force")
    assert world.run(run_id).status == "queued"


def test_6_cancel_mid_run_stops_every_child_and_its_model(world):
    run_id = world.queue(delay_s=2, shards=2, items=4)
    parent = world.start_runner(run_id, "--n-parallel", "2")
    until(lambda: len(world.model_containers()) == 2, what="both models")
    out = io.StringIO()
    ctx = Context(out=out, make_session=world.factory, make_storage=lambda: world.storage)
    try:
        assert main(["run", "cancel", world.run(run_id).hid], ctx) == 0
    finally:
        ctx.session.close()   # an open transaction would block the test DB's teardown

    assert world.wait(run_id, "cancelled").status == "cancelled"
    until(lambda: not world.model_containers(), what="the models to stop")
    world.runner_done(parent)
    assert {r.status for r in world.runners(parent)} == {"stopped"}


def test_7_submit_starts_nothing(world, monkeypatch):
    """A plain submit only writes a queued run; no container, no process, no cost."""
    before = docker("ps", "-aq")
    out = io.StringIO()
    monkeypatch.setenv("PROTOPS_USER", "alice")

    ctx = Context(out=out, make_session=world.factory, make_storage=lambda: world.storage)
    try:
        code = main(["run", "submit", "--model", MODEL_IMAGE, "--task", "score", "--sequences", "seq:MKTAYIAK"], ctx)
    finally:
        ctx.session.close()

    hid = out.getvalue().split()[0]
    assert code == 0 and f"start it:  protops runner start --run {hid}" in out.getvalue()
    assert docker("ps", "-aq") == before
    with world.factory() as session:
        from protops_db.handles import get_by_handle

        run = get_by_handle(session, hid, expected="RUN")
        world.run_ids.append(run.id)
        assert run.status == "queued"
