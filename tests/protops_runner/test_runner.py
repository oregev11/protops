"""The runner: one run, its shards one after another, GPU check, takeover,
lost claim, drain. Real Postgres with real commits (a runner opens its own sessions and a heartbeat
thread); models are faked: `drive` stands in for drive_shard, or drive_shard runs a scripted model."""

import threading
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select, update

from protops_compute import JobSpec, Started
from protops_core import ScoreValue, SequenceRecord
from protops_db import kinds
from protops_db.database import make_session_factory
from protops_db.models import (
    ComputeHost, ComputeLease, Run, RunInput, RunInputPart, RunShard, Runner as RunnerRow, RunnerClaim, Score,
    SequenceRow,
)
from protops_db.runs import InputItem, add_run_inputs, create_run
from protops_db.workloads import create_shard, roll_up_run, set_shard_status
from protops_orchestrator.orchestrator import RELEASED
from protops_runner.runner import (
    Runner, RunnerSetupError, drive_shard, host_traits, provider_for, resolve_gpu,
)
from protops_service.local_port import LocalRunnerPort
from protops_storage.local import LocalStorage

from tests.protops_orchestrator.conftest import ENDPOINT, FakeCompute, ScriptedClient, page
from protops_service.convert import claimed_shard
from protops_wire.dto import FinishReq, PageReq, StartedReq
from tests.support.ports import runner_on

FAST = dict(heartbeat_s=0.05, poll_s=0.02)


# --- GPU detection and the GPU check (pure) ---------------------------------------------------


def _run(gpu):
    return SimpleNamespace(hid="RUN-7", gpu=gpu)


@pytest.mark.parametrize("run_gpu, flag, force, devices, gpu_type, expected", [
    (None, None, False, [], None, None),                    # a CPU run on a laptop
    ("A10G", None, False, ["0"], "A10G", "A10G"),           # the run's own GPU
    ("any", "T4", False, ["0"], "T4", "T4"),                # `any` takes any one GPU
    ("A100", "A10G", True, ["0"], "A10G", "A10G"),          # forced
    ("A100", None, False, ["0"], "A100-SXM4-40GB", "A100"),  # a longer nvidia-smi name still matches
])
def test_the_runner_gives_the_run_its_gpu_or_a_forced_one(run_gpu, flag, force, devices, gpu_type, expected):
    assert resolve_gpu(_run(run_gpu), flag, force, devices, gpu_type) == expected


@pytest.mark.parametrize("run_gpu, flag, force, devices, gpu_type, match", [
    ("A100", "A10G", False, ["0"], "A10G", "pass --force"),
    ("A100:4", None, True, ["0", "1"], "A100", "needs 4 GPU"),       # forcing can't create hardware
    ("A10G", None, False, [], None, "needs 1 GPU"),
    ("A100", None, False, ["0"], "A10G", "needs A100 GPUs; this machine has A10G"),
])
def test_a_wrong_or_missing_gpu_is_refused(run_gpu, flag, force, devices, gpu_type, match):
    with pytest.raises(RunnerSetupError, match=match):
        resolve_gpu(_run(run_gpu), flag, force, devices, gpu_type)


# --- the runner against a real DB ---------------------------------------------------------------


@pytest.fixture
def world(db_engine, tmp_path):
    """A session factory, a host-name tag `r-<random>`, storage, and cleanup of what was made."""
    factory = make_session_factory(db_engine)
    tag = f"r-{uuid.uuid4().hex[:8]}"
    made: list[uuid.UUID] = []
    yield SimpleNamespace(factory=factory, tag=tag, storage=LocalStorage(str(tmp_path)), runs=made)
    with factory() as session:
        hosts = select(ComputeHost.id).where(ComputeHost.name.startswith(tag))
        runners = select(RunnerRow.id).where(RunnerRow.host_id.in_(hosts))
        items = select(RunInput.id).where(RunInput.run_id.in_(made))
        inputs = list(session.scalars(select(RunInputPart.ref_id).where(RunInputPart.input_id.in_(items))))
        session.execute(update(RunShard).where(RunShard.run_id.in_(made)).values(runner_id=None))
        for statement in (
            delete(RunnerClaim).where(RunnerClaim.runner_id.in_(runners)),
            delete(ComputeLease).where(ComputeLease.host_id.in_(hosts)),
            delete(Score).where(Score.run_id.in_(made)),
            delete(SequenceRow).where(SequenceRow.run_id.in_(made)),
            delete(RunShard).where(RunShard.run_id.in_(made)),
            delete(RunInputPart).where(RunInputPart.input_id.in_(items)),
            delete(RunInput).where(RunInput.run_id.in_(made)),
            delete(SequenceRow).where(SequenceRow.id.in_(inputs)),
            delete(RunnerRow).where(RunnerRow.host_id.in_(hosts)),
            delete(Run).where(Run.id.in_(made)),
            delete(ComputeHost).where(ComputeHost.name.startswith(tag)),
        ):
            session.execute(statement)
        session.commit()


def queue(world, shards=1, gpu=None) -> uuid.UUID:
    """A queued run with `shards` shards (one input item each), on a `--model-endpoint`."""
    with world.factory() as session:
        run = create_run(session, model_name="mock", model_version="0.1", task="score", params={}, gpu=gpu,
                         n_shards=shards, submitted_by="alice", model_endpoint=ENDPOINT)
        refs = [SequenceRow.new_reference("MKTAYIAK") for _ in range(shards)]
        session.add_all(refs)
        session.flush()
        add_run_inputs(session, run.id, [InputItem(str(i + 1), ((kinds.SEQUENCE, r.id),)) for i, r in enumerate(refs)])
        for i in range(shards):
            create_shard(session, run.id, shard_index=i, item_from=i + 1, item_to=i + 1)
        session.commit()
        world.runs.append(run.id)
        return run.id


class Recorder:
    """A fake `drive`: marks the shard succeeded after `seconds`, recording which shard ran on which GPUs."""

    def __init__(self, seconds=0.05, until=None, on_start=None):
        self.seconds, self.until, self.on_start = seconds, until, on_start
        self.driven = []
        self.started = threading.Event()   # set once a shard is being driven: a test's cue to signal the runner

    def after_start(self, action):
        """Call `action` from a thread once the shard is being driven (a fixed delay raced the runner's start under load)."""
        threading.Thread(target=lambda: self.started.wait(10) and action(), daemon=True).start()

    def __call__(self, port, storage, claim, runner_id, runner_hid, should_stop):
        self.started.set()
        if self.on_start:
            self.on_start(claim, runner_id)
        start = time.monotonic()
        while time.monotonic() - start < self.seconds or (self.until and not self.until()):
            if should_stop():
                return RELEASED
            time.sleep(0.01)
        cursor = claim.result_cursor or "0"   # the model "ran": its last page, through the real port
        port.started(claim.id, StartedReq(runner_id=runner_id, endpoint=ENDPOINT, model_name="mock", model_version="0.1",
                                          recipe=[], prep=None, nothing_to_send=False))
        port.accept_page(claim.id, PageReq(runner_id=runner_id, from_cursor=cursor, items=[], next_cursor=cursor,
                                           done=True, produced_count=0, total_expected=0, log_uri=None))
        self.driven.append((claim.shard_index, list(claim.devices)))
        return "succeeded"


def runner(world, run_id, *, devices=("0",), gpu_type="A10G", drive=None, host=None, **kwargs) -> Runner:
    return Runner(world.storage, run_id, port=LocalRunnerPort(world.factory, run_id, world.storage),
                  host=host or f"{world.tag}-host", devices=list(devices),
                  gpu_type=gpu_type if devices else None, drive=drive or Recorder(), started_by="alice",
                  **{**FAST, **kwargs})


def row(world, model, id_):
    with world.factory() as session:
        found = session.get(model, id_)
        session.expunge(found)
        return found


def test_a_runner_drives_its_runs_shards_in_order_then_exits_done(world):
    run_id = queue(world, shards=3, gpu="A10G")
    other = queue(world)
    drive = Recorder()
    r = runner(world, run_id, drive=drive)

    assert r.run() == "done"

    assert drive.driven == [(0, ["0"]), (1, ["0"]), (2, ["0"])]
    assert row(world, Run, run_id).status == "succeeded" and row(world, Run, other).status == "queued"
    me = row(world, RunnerRow, r.runner_id)
    assert (me.run_id, me.status, me.exit_reason, me.shards_claimed) == (run_id, "stopped", "done", 3)
    with world.factory() as session:   # every GPU given back
        assert session.scalar(select(func.count()).select_from(ComputeLease).where(
            ComputeLease.runner_id == r.runner_id, ComputeLease.released_at.is_(None))) == 0


def test_a_cpu_run_leases_no_gpu(world):
    run_id = queue(world, shards=2)
    drive = Recorder()

    assert runner(world, run_id, devices=(), drive=drive).run() == "done"
    assert drive.driven == [(0, []), (1, [])]


def test_shard_takes_only_that_shard(world):
    run_id = queue(world, shards=3)
    drive = Recorder()

    assert runner(world, run_id, devices=(), drive=drive, shard_index=1).run() == "done"
    assert [index for index, _ in drive.driven] == [1]


def test_a_failed_shard_is_rerun_with_shard(world):
    run_id = queue(world, shards=2)
    with world.factory() as session:
        first, second = sorted(session.scalars(select(RunShard).where(RunShard.run_id == run_id)),
                               key=lambda s: s.shard_index)
        set_shard_status(session, first.id, "succeeded")
        set_shard_status(session, second.id, "failed", error_summary="boom")
        roll_up_run(session, run_id)
        session.commit()
    assert row(world, Run, run_id).status == "failed"

    assert runner(world, run_id, devices=(), shard_index=1).run() == "done"
    assert row(world, Run, run_id).status == "succeeded"


def test_a_gpu_mismatch_registers_nothing(world):
    run_id = queue(world, gpu="A100")
    r = runner(world, run_id, gpu="A10G")

    with pytest.raises(RunnerSetupError, match="pass --force"):
        r.run()
    assert r.runner_id is None
    assert runner(world, run_id, gpu="A10G", force=True).run() == "done"


def test_no_free_gpu_is_refused_at_start(world):
    busy, mine = queue(world, gpu="A10G"), queue(world, gpu="A10G")
    holder = runner(world, busy, drive=Recorder(seconds=5))
    thread = threading.Thread(target=holder.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and row(world, Run, busy).status == "queued":
        time.sleep(0.02)   # wait until the holder has leased GPU 0 and started
    try:
        with pytest.raises(RunnerSetupError, match="1 free GPU"):
            runner(world, mine).run()
    finally:
        holder.release_now()
        thread.join(timeout=5)


def test_draining_finishes_the_current_shard_and_claims_no_more(world):
    run_id = queue(world, shards=3)
    drive = Recorder(seconds=0.3)
    r = runner(world, run_id, devices=(), drive=drive)
    drive.after_start(r.request_stop)

    assert r.run() == "stopped"
    assert [index for index, _ in drive.driven] == [0]


def test_sigterm_past_the_deadline_hands_the_shard_back_with_its_gpu(world):
    run_id = queue(world, gpu="A10G")
    drive = Recorder(until=lambda: False)
    r = runner(world, run_id, drive=drive, drain_timeout_s=0.1)
    drive.after_start(r.on_sigterm)

    assert r.run() == "sigterm"
    with world.factory() as session:
        shard = session.scalars(select(RunShard).where(RunShard.run_id == run_id)).one()
        assert shard.runner_id is None     # free for another runner
        held = session.scalars(select(ComputeLease).where(ComputeLease.shard_id == shard.id,
                                                          ComputeLease.released_at.is_(None))).all()
        assert [lease.device for lease in held] == ["0"]   # its model still runs there


def test_a_runner_that_slept_past_its_heartbeat_exits_and_hands_the_shard_back(world):
    """The laptop-lid case: on wake the runner sees it is stale, writes nothing more and,
    since nobody took the shard over, stops the model and gives the shard and its GPU back."""
    run_id = queue(world, gpu="A10G")

    def fall_asleep(claim, runner_id):
        with world.factory() as session:
            session.execute(update(RunnerRow).where(RunnerRow.id == runner_id)
                            .values(heartbeat_at=func.now() - timedelta(seconds=60)))
            session.commit()

    r = runner(world, run_id, drive=Recorder(until=lambda: False, on_start=fall_asleep))

    assert r.run() == "lost_claim"
    with world.factory() as session:
        shard = session.scalars(select(RunShard).where(RunShard.run_id == run_id)).one()
        assert shard.runner_id is None
        assert session.scalar(select(func.count()).select_from(ComputeLease).where(
            ComputeLease.shard_id == shard.id, ComputeLease.released_at.is_(None))) == 0
    assert row(world, RunnerRow, r.runner_id).exit_reason == "lost_claim"


# --- drive_shard: start, adopt, restart -------------------------------------------------------


class FakeProvider:
    def __init__(self, adoptable):
        self.adoptable = adoptable

    def adopt(self):
        return ENDPOINT if self.adoptable else None


class StartableCompute(FakeCompute):
    """FakeCompute that can also start a model (`start_job`: `start`, then `send`), recording each
    batch sent. Its model declares no recipe, so the default one bleaches."""

    METADATA = {"name": "mock-model", "version": "0.2.0", "tasks": ["score", "generate"], "contract_version": 2}

    def __init__(self, client, provider):
        super().__init__(client, provider)
        self.specs = []

    def start(self, model_image, task):
        return Started(ENDPOINT, dict(self.METADATA))

    def send(self, endpoint, task, batch):
        self.specs.append(JobSpec(model_image="", task=task, batch=batch))


def _taken_over_shard(world, written: int):
    """A running shard (cursor at `written`) whose runner died, and a fresh runner to take it."""
    run_id = queue(world)
    with world.factory() as session:
        shard = session.scalars(select(RunShard).where(RunShard.run_id == run_id)).one()
        set_shard_status(session, shard.id, "running")
        shard.result_cursor, shard.processed_count = str(written), written
        if written:
            item = session.scalars(select(RunInput).where(RunInput.run_id == run_id)).one()
            seq = SequenceRow.new_derived("MKV", run_id=run_id, input_item_id=item.id)
            session.add(seq)
            session.flush()
            session.add(Score(run_id=run_id, sequence_id=seq.id, input_item_id=item.id, metric="ll", value=-1.0))
        session.commit()
        return run_id, shard.id


def _drive(world, shard_id, adoptable, client):
    compute = StartableCompute(client, FakeProvider(adoptable))
    with world.factory() as session:
        run_id = session.get(RunShard, shard_id).run_id
    port = LocalRunnerPort(world.factory, run_id, world.storage)
    runner_id = runner_on(port, shard_id, host=f"{world.tag}-drive")
    with world.factory() as session:
        claim = claimed_shard(session, session.get(RunShard, shard_id))
    status = drive_shard(port, world.storage, claim, runner_id, "RNR-test", lambda: False,
                         provider_factory=lambda *a: compute.provider, compute_factory=lambda p: compute)
    return status, compute


def test_takeover_with_a_live_model_adopts_it_and_resumes_from_the_cursor(world):
    run_id, shard_id = _taken_over_shard(world, written=0)
    client = ScriptedClient([page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 8.0)])], "1", done=True)])

    status, compute = _drive(world, shard_id, adoptable=True, client=client)

    assert status == "succeeded" and compute.specs == []     # no new model was started
    assert client.since_calls[0] in (None, "0")


def test_takeover_with_no_model_restarts_the_shard_and_redoes_its_items(world):
    """Decision "a": the partial outputs go, a fresh model redoes the shard, every item once."""
    run_id, shard_id = _taken_over_shard(world, written=1)
    client = ScriptedClient([page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 8.0)])], "1", done=True)])

    status, compute = _drive(world, shard_id, adoptable=False, client=client)

    assert status == "succeeded" and len(compute.specs) == 1   # a fresh model got the shard's items
    assert client.since_calls[0] in (None, "0")               # from the start, not from the old cursor
    with world.factory() as session:
        assert session.scalar(select(func.count()).select_from(Score).where(Score.run_id == run_id)) == 1
        assert session.scalar(select(func.count()).select_from(SequenceRow).where(SequenceRow.run_id == run_id)) == 0
        assert session.get(RunShard, shard_id).prep["sent"] == 1  # bleached again when it restarted


def test_handing_the_shard_back_also_stops_the_runner(world):
    run_id = queue(world)
    drive = Recorder(until=lambda: False)
    r = runner(world, run_id, devices=(), drive=drive)
    drive.after_start(r.release_now)

    assert r.run() == "stopped" and drive.driven == []   # handed back once, not claimed again
    assert row(world, RunnerRow, r.runner_id).shards_claimed == 1


def test_a_runner_restarted_on_the_same_machine_takes_the_shard_over_with_its_gpu(world):
    """Kill -> restart here: the dead runner's GPU is still leased (its model may live on), and
    the new runner inherits it with the shard instead of refusing for lack of a free GPU."""
    run_id = queue(world, gpu="A10G")
    with world.factory() as session:   # a runner that died mid-shard on GPU 0 of this host
        from protops_db.workloads import claim_next_shard, lease_gpus, register_host, register_runner

        host = register_host(session, name=f"{world.tag}-host", devices=["0"], gpu_type="A10G")
        dead = register_runner(session, host_id=host.id, run_id=run_id)
        leases = lease_gpus(session, host.id, dead.id)
        shard = claim_next_shard(session, dead.id, lease_ids=[l.id for l in leases])
        set_shard_status(session, shard.id, "running")
        session.execute(update(RunnerRow).where(RunnerRow.id == dead.id)
                        .values(heartbeat_at=func.now() - timedelta(seconds=60)))
        session.execute(update(ComputeLease).where(ComputeLease.runner_id == dead.id)
                        .values(heartbeat_at=func.now() - timedelta(seconds=60)))
        session.commit()
    drive = Recorder()

    assert runner(world, run_id, drive=drive).run() == "done"
    assert drive.driven == [(0, ["0"])] and row(world, Run, run_id).status == "succeeded"


def test_a_model_that_dies_at_startup_leaves_its_last_words(world):
    """It was torn down by Compute.submit before any log pump started; its output must survive."""
    run_id = queue(world)

    class DiesAtStartup:
        final_logs = ["2026-10-08T10:00:00Z ImportError: no module named torch"]

        def provision(self, image):
            raise RuntimeError("protops-model-x never became healthy")

        def teardown(self, endpoint):
            pass

    heir = runner(world, run_id, devices=(), drive=lambda *args: drive_shard(
        *args, provider_factory=lambda run, shard, devices, runner_hid: DiesAtStartup()))
    heir.run()

    with world.factory() as session:
        run = session.get(Run, run_id)
        assert run.status == "failed"
        assert world.storage.get(run.shards[0].model_log_uri).decode() == "2026-10-08T10:00:00Z ImportError: no module named torch\n"


def test_a_shard_that_fails_to_start_leaves_a_runner_log(world):
    """No orchestrator poll ever happens, yet `run logs --runner` must say what the runner saw."""
    run_id = queue(world)

    class NeverHealthy:
        final_logs = []

        def provision(self, image):
            raise RuntimeError("http://model:8000 not healthy after 60s")

        def teardown(self, endpoint):
            pass

    runner(world, run_id, devices=(), drive=lambda *args: drive_shard(
        *args, provider_factory=lambda run, shard, devices, runner_hid: NeverHealthy())).run()

    with world.factory() as session:
        run = session.get(Run, run_id)
        text = world.storage.get(run.log_uri).decode()
        assert f"{run.hid}: {run.shards[0].hid} did not start: " in text and "not healthy after 60s" in text


def test_an_image_runs_model_container_is_labelled_with_readable_ids(world):
    """The model carries RUN-n / SHD-n / RNR-n like its runner, plus the shard uuid."""
    run_id = queue(world)
    with world.factory() as session:
        session.get(Run, run_id).model_image = "protops-model-mock-model@sha256:abc"
        session.commit()
    seen = {}

    def drive(port, storage, claim, runner_id, runner_hid, should_stop):
        seen["labels"] = provider_for(claim.run, claim, claim.devices, runner_hid)._labels()
        seen["hids"] = (claim.run.hid, claim.hid, runner_hid, str(claim.id))
        return Recorder()(port, storage, claim, runner_id, runner_hid, should_stop)

    runner(world, run_id, devices=(), drive=drive).run()

    run_hid, shard_hid, runner_hid, shard_id = seen["hids"]
    assert seen["labels"] == {"protops.role": "model", "protops.run": run_hid, "protops.shard": shard_hid,
                              "protops.runner": runner_hid, "protops.shard-id": shard_id}


def test_a_shard_whose_driving_crashes_before_it_starts_is_failed_not_left_queued(world):
    """A crash before start_job (e.g. its provider can't be built) used to leave the shard queued
    under a runner that moved on, so `run wait` never ended."""
    run_id = queue(world)

    def broken_drive(*args):
        raise RuntimeError("no Docker here")

    assert runner(world, run_id, devices=(), drive=broken_drive).run() == "done"

    with world.factory() as session:
        run = session.get(Run, run_id)
        assert run.status == "failed"
        assert run.shards[0].error_summary.endswith("could not drive it: no Docker here")


def test_a_running_shard_whose_driver_crashes_is_left_for_a_takeover(world):
    """Only a never-started shard is failed by the runner; a running one may still have its model."""
    run_id = queue(world)

    def crash_mid_shard(port, storage, claim, runner_id, runner_hid, should_stop):
        port.started(claim.id, StartedReq(runner_id=runner_id, endpoint=ENDPOINT, model_name="mock",
                                          model_version="0.1", recipe=[], prep=None, nothing_to_send=False))
        raise RuntimeError("DB connection reset")

    runner(world, run_id, devices=(), drive=crash_mid_shard).run()

    with world.factory() as session:
        assert session.get(Run, run_id).shards[0].status == "running"


# --- several users on one box ----------------------------------------------------------


def _hold_gpus(world, devices, user="dana"):
    """Another user's live runner on this test's host, holding `devices`; returns its (runner hid, run hid, lease ids)."""
    from protops_db.workloads import lease_gpus, register_host, register_runner

    other_run = queue(world, gpu="A10G")
    with world.factory() as session:
        host = register_host(session, name=f"{world.tag}-host", devices=["0", "1"], gpu_type="A10G")
        holder = register_runner(session, host_id=host.id, run_id=other_run, started_by=user)
        leases = lease_gpus(session, host.id, holder.id, n=len(devices))
        session.commit()
        return holder.hid, session.get(Run, other_run).hid, [lease.id for lease in leases]


def test_a_busy_box_refuses_naming_who_holds_its_gpus_and_registers_nothing(world):
    holder, holder_run, _ = _hold_gpus(world, ["0", "1"])
    run_id = queue(world, gpu="A10G")
    r = runner(world, run_id, devices=("0", "1"))

    with pytest.raises(RunnerSetupError) as caught:
        r.run()

    run_hid = row(world, Run, run_id).hid
    assert str(caught.value) == (f"{run_hid} needs 1 free GPU(s) on {world.tag}-host; 0 free: GPU0 {holder} (dana, "
                                 f"{holder_run}), GPU1 {holder} (dana, {holder_run}) (--wait to wait for one)")
    assert r.runner_id is None


def test_with_wait_a_runner_waits_for_a_gpu_then_runs(world):
    from protops_db.workloads import release_leases

    _, _, lease_ids = _hold_gpus(world, ["0", "1"])
    run_id = queue(world, gpu="A10G")
    released = []

    def other_user_finishes(seconds):   # the first poll finds the box full; then dana's runner lets go
        if not released:
            with world.factory() as session:
                release_leases(session, [session.get(ComputeLease, i) for i in lease_ids])
                session.commit()
            released.append(True)

    drive = Recorder()
    r = runner(world, run_id, devices=("0", "1"), drive=drive, wait_s=60, sleep=other_user_finishes)

    assert r.run() == "done" and released and len(drive.driven) == 1
    assert row(world, RunnerRow, r.runner_id).status == "stopped"


def test_with_wait_a_runner_gives_up_after_its_duration_and_says_so(world):
    _hold_gpus(world, ["0", "1"])
    run_id = queue(world, gpu="A10G")
    r = runner(world, run_id, devices=("0", "1"), wait_s=0.2, poll_s=0.05)

    with pytest.raises(RunnerSetupError, match=r"0 free: GPU0 .* \(waited 0s; --wait longer\?\)"):
        r.run()
    stopped = row(world, RunnerRow, r.runner_id)   # it registered first, so `runner start` saw it come up
    assert stopped.status == "stopped" and "0 free" in stopped.last_error


def test_two_users_on_one_box_share_one_host_row_and_never_one_gpu(world):
    from protops_db.workloads import claim_next_shard, lease_gpus, register_host, register_runner

    runs = [queue(world, gpu="A10G"), queue(world, gpu="A10G")]
    with world.factory() as session:
        hosts, devices = set(), []
        for user, run_id in zip(("alice", "dana"), runs):
            host = register_host(session, name=f"{world.tag}-host", devices=["0", "1"], gpu_type="A10G")
            runner_row = register_runner(session, host_id=host.id, run_id=run_id, started_by=user)
            leases = lease_gpus(session, host.id, runner_row.id)
            claim_next_shard(session, runner_row.id, lease_ids=[l.id for l in leases])
            hosts.add(host.id)
            devices += [l.device for l in leases]
        session.commit()

    assert len(hosts) == 1 and sorted(devices) == ["0", "1"]


@pytest.mark.parametrize("value, seconds", [(None, None), ("forever", float("inf")), ("30m", 1800.0), ("45", 45.0)])
def test_wait_flag_values(value, seconds):
    from protops_runner.runner import wait_seconds

    assert wait_seconds(value) == seconds


# --- --hold-on-failure --------------------------------------------------------


class FailingWithAModel:
    """A fake `drive`: the shard's model came up, then the shard failed (its model left running,
    as the orchestrator does under a hold)."""

    def __call__(self, port, storage, claim, runner_id, runner_hid, should_stop):
        port.started(claim.id, StartedReq(runner_id=runner_id, endpoint="http://protops-model-x:8000",
                                          model_name="mock", model_version="0.1", recipe=[], prep=None,
                                          nothing_to_send=False))
        port.finish_shard(claim.id, FinishReq(runner_id=runner_id, mode="failed", message="CUDA out of memory"))
        return "failed"


@pytest.fixture
def torn_down(monkeypatch):
    """Records which shards' models the runner stopped (no Docker here)."""
    import protops_runner.runner as runner_module

    stopped = []
    real = runner_module.provider_for

    def provider_for(run, shard, devices, runner_hid):
        provider = real(run, shard, devices, runner_hid)
        provider.teardown = lambda endpoint: stopped.append((shard.hid, endpoint))
        return provider

    monkeypatch.setattr(runner_module, "provider_for", provider_for)
    return stopped


def _held(world, r, ends_hold=None):
    """Run `r` in a thread; once it is holding, call `ends_hold(runner_id)` (or let the hold run out)."""
    from protops_db.workloads import runner_state

    result = {}
    thread = threading.Thread(target=lambda: result.update(reason=r.run()))
    thread.start()
    seen = {}
    for _ in range(200):
        if r.runner_id is not None:
            with world.factory() as session:
                me = session.get(RunnerRow, r.runner_id)
                if me is not None and me.holding_until is not None:   # the row may not be committed yet
                    seen["state"] = runner_state(me, session.scalar(select(func.now())))
                    seen["leases"] = session.scalar(select(func.count()).select_from(ComputeLease).where(
                        ComputeLease.runner_id == r.runner_id, ComputeLease.released_at.is_(None)))
                    break
        time.sleep(0.02)
    if ends_hold:
        ends_hold(r.runner_id)
    thread.join(timeout=10)
    return result.get("reason"), seen


def test_a_failed_shard_keeps_its_model_and_gpu_until_the_hold_ends(world, torn_down):
    run_id = queue(world, gpu="A10G")
    r = runner(world, run_id, devices=("0",), drive=FailingWithAModel(), hold_on_failure_s=0.5, poll_s=0.05)

    reason, seen = _held(world, r)

    assert seen == {"state": "holding", "leases": 1}               # model up, GPU still leased, state shown
    assert reason == "done" and len(torn_down) == 1                # then stopped, and the GPU given back
    with world.factory() as session:
        assert session.get(RunnerRow, r.runner_id).holding_until is None
        assert session.scalar(select(func.count()).select_from(ComputeLease).where(
            ComputeLease.runner_id == r.runner_id, ComputeLease.released_at.is_(None))) == 0


@pytest.mark.parametrize("how", ["run cancel", "runners stop --now"])
def test_cancel_or_stop_now_ends_a_hold_early(world, torn_down, how):
    from protops_db.workloads import end_holds, stop_runner

    run_id = queue(world)
    r = runner(world, run_id, devices=(), drive=FailingWithAModel(), hold_on_failure_s=3600, poll_s=0.05)

    def end(runner_id):
        with world.factory() as session:
            if how == "run cancel":
                assert [x.id for x in end_holds(session, run_id)] == [runner_id]
            else:
                stop_runner(session, runner_id, now=True)
            session.commit()

    start = time.monotonic()
    reason, seen = _held(world, r, ends_hold=end)

    assert seen["state"] == "holding" and time.monotonic() - start < 5   # not an hour
    assert len(torn_down) == 1 and reason in ("done", "stopped")


def test_without_a_hold_a_failed_shards_gpu_is_freed_at_once(world, torn_down):
    run_id = queue(world, gpu="A10G")
    r = runner(world, run_id, devices=("0",), drive=FailingWithAModel())

    assert r.run() == "done" and torn_down == []   # the orchestrator stopped the model itself
    with world.factory() as session:
        assert session.get(RunnerRow, r.runner_id).holding_until is None


def test_a_rented_machine_reports_its_price_and_a_laptop_none():
    assert host_traits({"RUNNER_SPOT": "1", "RUNNER_USD_PER_HOUR": "0.35", "RUNNER_INSTANCE_TYPE": "g4dn.xlarge"}) == {
        "instance_type": "g4dn.xlarge", "spot": True, "usd_per_hour": 0.35}
    assert host_traits({}) == {"instance_type": None, "spot": False, "usd_per_hour": None}


def test_max_lifetime_hands_the_shard_back_and_exits_max_lifetime(world):
    """A rented machine ends. The shard still going is free for another runner (cursor kept), and
    the runner row says why it left."""
    run_id = queue(world, gpu="A10G")
    r = runner(world, run_id, drive=Recorder(until=lambda: False), max_lifetime_s=0.2)

    assert r.run() == "max_lifetime"
    assert row(world, RunnerRow, r.runner_id).exit_reason == "max_lifetime"
    with world.factory() as session:
        shard = session.scalars(select(RunShard).where(RunShard.run_id == run_id)).one()
        assert shard.runner_id is None and shard.status != "succeeded"   # free; another runner resumes it


def test_a_runner_that_finishes_before_its_lifetime_exits_done(world):
    r = runner(world, queue(world), devices=(), max_lifetime_s=3600)
    assert r.run() == "done"


def test_a_start_past_its_spot_deadline_does_not_run():
    """`--start-by`: capacity that arrives after the deadline must not start a run nobody waits for."""
    from datetime import datetime, timedelta, timezone

    from protops_runner.runner import RunnerSetupError, check_start_by

    now = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
    check_start_by(None, now=now)
    check_start_by((now + timedelta(minutes=1)).isoformat(), now=now)
    with pytest.raises(RunnerSetupError, match="past its deadline"):
        check_start_by((now - timedelta(minutes=1)).isoformat(), now=now)
    with pytest.raises(RunnerSetupError, match="not an ISO time"):
        check_start_by("tomorrow", now=now)
