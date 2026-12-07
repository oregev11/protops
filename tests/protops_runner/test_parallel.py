"""`--n-parallel K`: a parent starts K child runners for one run; each
takes shards until none is left, on its own GPU. Children run as threads here (a `Popen`-like
handle around a real `Runner`), against real Postgres; models are faked by `Recorder`."""

import argparse
import subprocess
import threading
import time
import uuid

import pytest
from sqlalchemy import select

from protops_db.models import Run, Runner as RunnerRow
from protops_runner.parallel import ParentRunner, plan_children
from protops_runner.runner import Runner, RunnerSetupError, add_arguments
from protops_service.local_port import LocalRunnerPort

from .test_runner import FAST, Recorder, queue, row, world  # noqa: F401  (world is a fixture)


# --- how many children (pure) -------------------------------------------------------------------


@pytest.mark.parametrize("n, unfinished, per_shard, usable, expected", [
    (4, 10, 1, 4, (4, None)),
    (4, 2, 1, 4, (2, None)),                                                   # no more children than shards
    (4, 10, 1, 2, (2, "only 2 GPU(s) free for 4 children: starting 2")),       # GPUs cap it, with a warning
    (2, 10, 4, 8, (2, None)),                                                  # A100:4 children: 4 GPUs each
    (3, 10, 0, 0, (3, None)),                                                  # a CPU run gets all K
])
def test_the_parent_starts_as_many_children_as_fit(n, unfinished, per_shard, usable, expected):
    assert plan_children(n, unfinished, per_shard, usable) == expected


def test_no_free_gpu_for_any_child_is_refused():
    with pytest.raises(RunnerSetupError, match="no free GPUs for a child"):
        plan_children(2, 5, 1, 0)


# --- parent + children against a real DB ----------------------------------------------------


class ThreadChild:
    """A child runner in a thread, behaving like `subprocess.Popen` for the parent."""

    def __init__(self, runner: Runner, prepare=None):
        self.runner = runner
        if prepare:
            prepare(runner)
        self.reason: str | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        self.reason = self.runner.run()

    def poll(self):
        if self.thread.is_alive():
            return None
        return 1 if self.reason in (None, "crashed") else 0   # a non-zero exit, like a failed process

    def wait(self, timeout=None):
        self.thread.join(timeout)
        if self.thread.is_alive():
            raise subprocess.TimeoutExpired("child", timeout)
        return 0

    def terminate(self):
        self.runner.on_sigterm()


def spawner(world, drive, devices, gpu_type="A10G", prepare=None):
    """Spawn children from the parent's own arguments, as the image's `runner` role would;
    `prepare(runner)` runs before each child starts."""
    parser = argparse.ArgumentParser()
    add_arguments(parser)
    spawned = []

    def spawn(args):
        parsed = parser.parse_args(args)
        child_run = uuid.UUID(parsed.run)
        child = ThreadChild(Runner(world.storage, child_run, port=LocalRunnerPort(world.factory, child_run, world.storage),
                                   host=f"{world.tag}-host", devices=list(devices), gpu_type=gpu_type if devices else None, drive=drive,
                                   parent_id=uuid.UUID(parsed.parent), gpu=parsed.gpu, force=parsed.force,
                                   started_by="alice", drain_timeout_s=0.2, **FAST), prepare)
        spawned.append(child)
        return child

    return spawn, spawned


def parent(world, run_id, n, spawn, devices=("0", "1"), **kwargs) -> ParentRunner:
    return ParentRunner(LocalRunnerPort(world.factory, run_id, world.storage), run_id, n, host=f"{world.tag}-host", devices=list(devices),
                        gpu_type="A10G" if devices else None, spawn=spawn, started_by="alice", heartbeat_s=0.05,
                        **kwargs)


def test_two_children_share_four_shards_on_two_gpus(world):
    run_id = queue(world, shards=4, gpu="A10G")
    drive = Recorder(seconds=0.2)
    spawn, children = spawner(world, drive, devices=("0", "1"))
    p = parent(world, run_id, 2, spawn)

    assert p.run() == "done"

    assert len(children) == 2 and {c.reason for c in children} == {"done"}
    assert sorted(index for index, _ in drive.driven) == [0, 1, 2, 3]       # every shard once
    assert {tuple(devices) for _, devices in drive.driven} == {("0",), ("1",)}   # both GPUs used
    assert row(world, Run, run_id).status == "succeeded"
    with world.factory() as session:
        kids = session.scalars(select(RunnerRow).where(RunnerRow.parent_id == p.runner_id)).all()
        assert len(kids) == 2 and {k.run_id for k in kids} == {run_id}
        assert sum(k.shards_claimed for k in kids) == 4
    assert row(world, RunnerRow, p.runner_id).exit_reason == "done"


def test_fewer_free_gpus_than_asked_starts_what_fits(world, caplog):
    run_id = queue(world, shards=4, gpu="A10G")
    spawn, children = spawner(world, Recorder(), devices=("0", "1"))

    assert parent(world, run_id, 3, spawn).run() == "done"
    assert len(children) == 2 and "only 2 GPU(s) free for 3 children: starting 2" in caplog.text


def test_cpu_runs_start_all_k_children(world):
    run_id = queue(world, shards=3)
    drive = Recorder(seconds=0.2)
    spawn, children = spawner(world, drive, devices=())

    assert parent(world, run_id, 3, spawn, devices=()).run() == "done"
    assert len(children) == 3 and sorted(index for index, _ in drive.driven) == [0, 1, 2]


def test_stopping_the_parent_drains_its_children(world):
    run_id = queue(world, shards=4)
    started, parent_ref = [], []
    # stop once BOTH children are on their first shard. A fixed timer (0.1 s) fired before the children existed on a loaded machine:
    # the parent then rightly stopped with no children, and the assertions below saw an empty set (15 of 20 runs under load).
    drive = Recorder(seconds=0.3, on_start=lambda claim, runner_id: (started.append(claim.shard_index),
                                                                     len(started) == 2 and parent_ref[0].request_stop()))
    spawn, children = spawner(world, drive, devices=())
    p = parent(world, run_id, 2, spawn, devices=())
    parent_ref.append(p)

    assert p.run() == "stopped"
    assert {c.reason for c in children} == {"stopped"} and len(children) == 2
    assert len(drive.driven) == 2                       # each child finished its first shard only


def test_sigterm_on_the_parent_reaches_its_children(world):
    run_id = queue(world, shards=2)
    spawn, children = spawner(world, Recorder(until=lambda: False), devices=())
    p = parent(world, run_id, 2, spawn, devices=())
    threading.Timer(0.15, p.on_sigterm).start()

    assert p.run() == "sigterm"
    assert {c.reason for c in children} == {"sigterm"}


def test_a_child_that_dies_mid_shard_leaves_it_to_a_sibling(world):
    """One child goes silent on its first shard (a lost claim, like a killed process); the shard is
    handed back and its sibling finishes it: every shard still done exactly once."""
    from datetime import timedelta

    from sqlalchemy import func, update

    run_id = queue(world, shards=2)
    first = threading.Event()

    def go_silent_once(claim, runner_id):
        if not first.is_set():
            first.set()
            with world.factory() as session:
                session.execute(update(RunnerRow).where(RunnerRow.id == runner_id)
                                .values(heartbeat_at=func.now() - timedelta(seconds=60)))
                session.commit()

    class SilentOnce(Recorder):
        def __call__(self, port, storage, claim, runner_id, runner_hid, should_stop):
            if not first.is_set():
                go_silent_once(claim, runner_id)
                while not should_stop():
                    time.sleep(0.01)
                return "released"
            return super().__call__(port, storage, claim, runner_id, runner_hid, should_stop)

    drive = SilentOnce(seconds=0.3)
    spawn, children = spawner(world, drive, devices=())

    assert parent(world, run_id, 2, spawn, devices=()).run() == "done"
    assert sorted(c.reason for c in children) == ["done", "lost_claim"]
    assert sorted(index for index, _ in drive.driven) == [0, 1]
    assert row(world, Run, run_id).status == "succeeded"


def test_shard_with_n_parallel_is_one_plain_runner():
    from types import SimpleNamespace

    from protops_runner.runner import runner_from_args

    args = lambda **kw: SimpleNamespace(**{"run": "RUN-7", "shard": None, "gpu": None, "force": False,
                                           "n_parallel": 1, "parent": None, **kw})
    run_id = uuid.uuid4()
    build = lambda a: runner_from_args(a, None, lambda value: run_id, lambda rid: LocalRunnerPort(lambda: None, rid))

    assert isinstance(build(args(n_parallel=3)), ParentRunner)
    assert isinstance(build(args(n_parallel=3, shard=1)), Runner)       # --shard implies --n-parallel 1
    assert build(args(parent=str(run_id))).parent_id == run_id           # a child knows its parent


def test_a_failed_child_makes_the_parent_say_crashed_not_done(world):
    run_id = queue(world, shards=2)

    def break_its_loop(runner):
        def crash():
            raise RuntimeError("loop crashed")
        runner._loop = crash

    spawn, children = spawner(world, Recorder(), devices=(), prepare=break_its_loop)

    assert parent(world, run_id, 2, spawn, devices=()).run() == "crashed"
    assert {c.reason for c in children} == {"crashed"}


def test_with_wait_the_parent_registers_then_waits_and_passes_wait_to_its_children(world):
    """`runner start --n-parallel 2 --wait` on a full box: the parent shows up at once, waits,
    and its children wait too (another user may take a GPU before a child leases it)."""
    from protops_db.models import ComputeLease
    from protops_db.workloads import lease_gpus, register_host, register_runner, release_leases

    other = queue(world, gpu="A10G")
    with world.factory() as session:
        host = register_host(session, name=f"{world.tag}-host", devices=["0", "1"], gpu_type="A10G")
        holder = register_runner(session, host_id=host.id, run_id=other, started_by="dana")
        lease_ids = [l.id for l in lease_gpus(session, host.id, holder.id, n=2)]
        session.commit()
    run_id = queue(world, shards=2, gpu="A10G")
    child_args, seen_registered = [], []

    def spawn(args):
        child_args.append(args)
        return ThreadChild(Runner(world.storage, run_id, port=LocalRunnerPort(world.factory, run_id, world.storage),
                                  host=f"{world.tag}-host", devices=["0", "1"],
                                  gpu_type="A10G", drive=Recorder(), parent_id=uuid.UUID(args[args.index("--parent") + 1]),
                                  started_by="alice", **FAST), None)

    def dana_finishes(seconds):
        seen_registered.append(p.runner_id is not None)   # the parent was registered while it waited
        with world.factory() as session:
            release_leases(session, [session.get(ComputeLease, i) for i in lease_ids])
            session.commit()

    p = parent(world, run_id, 2, spawn, wait_s=60, sleep=dana_finishes)

    assert p.run() == "done" and seen_registered == [True]
    assert all(args[args.index("--wait") + 1] == "60s" for args in child_args) and len(child_args) == 2


def test_the_max_lifetime_flag_is_the_runners_own():
    import argparse

    from protops_runner.runner import add_arguments

    parser = argparse.ArgumentParser()
    add_arguments(parser)
    assert parser.parse_args(["--run", "RUN-1", "--max-lifetime", "7200s"]).max_lifetime == "7200s"
