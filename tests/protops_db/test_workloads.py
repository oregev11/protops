"""Shards, hosts, GPU leases and runners (one runner per run): a runner only
takes shards of its own run, two runners never take the same shard or the same GPU, a dead
runner's shard is taken over, and a run is the roll-up of its shards."""

import re
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError

from protops_db.database import make_session_factory
from protops_db.handles import get_by_handle
from protops_db.models import ComputeHost, ComputeLease, Run, RunShard, Runner, RunnerClaim
from protops_db.runs import create_run
from protops_db.workloads import (
    CLAIMABLE_SHARDS_SQL,
    RUNNER_ALIVE_S,
    cancel_run,
    claim_next_shard,
    claimable_count,
    create_shard,
    fail_run,
    finish_claim,
    free_gpus,
    heartbeat,
    lease_gpus,
    live_runners,
    lost_claim,
    register_host,
    register_runner,
    release_leases,
    release_shard,
    roll_up_run,
    runner_state,
    set_runner_status,
    set_shard_status,
)

pytestmark = pytest.mark.integration


def _run(session, shards=1, user="alice") -> Run:
    """A queued run with `shards` shards numbered 0..shards-1."""
    run = create_run(session, model_name="mock", model_version="0.1", task="score", params={})
    run.submitted_by, run.n_shards = user, shards
    for i in range(shards):
        create_shard(session, run.id, shard_index=i)
    return run


def _shards(session, run: Run) -> list[RunShard]:
    return list(session.scalars(select(RunShard).where(RunShard.run_id == run.id).order_by(RunShard.shard_index)))


def _runner(session, run: Run, host="lab-1", devices=("0",), user="alice", parent=None) -> Runner:
    host_row = register_host(session, name=host, devices=list(devices), gpu_type="A10G" if devices else None)
    return register_runner(session, host_id=host_row.id, run_id=run.id, started_by=user,
                           parent_id=parent.id if parent else None)


def _silence(session, runner: Runner, seconds: int = RUNNER_ALIVE_S + 5) -> None:
    """Make `runner` and its leases look dead: last heartbeat `seconds` ago by the DB's clock."""
    then = func.now() - timedelta(seconds=seconds)
    session.execute(update(Runner).where(Runner.id == runner.id).values(heartbeat_at=then))
    session.execute(update(ComputeLease).where(ComputeLease.runner_id == runner.id).values(heartbeat_at=then))
    session.expire_all()


# --- runners and hosts --------------------------------------------------------------------------


def test_a_registered_runner_serves_one_run_and_has_readable_ids(db_session):
    run, other = _run(db_session), _run(db_session)
    runner = _runner(db_session, run)

    assert runner.hid.startswith("RNR-") and runner.host.hid.startswith("HST-")
    assert runner.run_id == run.id and runner_state(runner) == "alive"
    assert runner in live_runners(db_session, run_id=run.id)
    assert runner not in live_runners(db_session, run_id=other.id)
    assert get_by_handle(db_session, runner.hid, expected="RNR") is runner


def test_a_runner_remembers_the_image_it_started_from(db_session):
    run = _run(db_session)
    host = register_host(db_session, name="lab-1", devices=[], gpu_type=None)
    named = register_runner(db_session, host_id=host.id, run_id=run.id, image="reg/protops:37c0f909d73e")
    manual = register_runner(db_session, host_id=host.id, run_id=run.id)
    assert (named.image, manual.image) == ("reg/protops:37c0f909d73e", None)


def test_a_child_runner_points_at_its_parent(db_session):
    run = _run(db_session)
    parent = _runner(db_session, run)
    child = _runner(db_session, run, parent=parent)

    assert (child.parent_id, child.run_id, child.host_id) == (parent.id, run.id, parent.host_id)


def test_alive_dead_draining_and_stopped(db_session):
    runner = _runner(db_session, _run(db_session))
    now = runner.heartbeat_at

    assert runner_state(runner, now + timedelta(seconds=RUNNER_ALIVE_S)) == "alive"
    assert runner_state(runner, now + timedelta(seconds=RUNNER_ALIVE_S + 1)) == "dead"
    set_runner_status(db_session, runner.id, "draining")
    assert runner_state(runner, now) == "draining"
    set_runner_status(db_session, runner.id, "stopped", exit_reason="done")
    assert (runner_state(runner), runner.exit_reason) == ("stopped", "done")
    assert runner not in live_runners(db_session)


def test_one_live_host_per_name_and_a_cpu_host_has_no_gpus(db_session):
    first = register_host(db_session, name="lab-1", devices=["0"], gpu_type="A10G")
    again = register_host(db_session, name="lab-1", devices=["0", "1"], gpu_type="A10G")
    laptop = register_host(db_session, name="laptop", devices=[])

    assert again.id == first.id and (again.devices, again.gpu_type) == (["0", "1"], "A10G")
    assert (laptop.devices, laptop.gpu_type) == ([], None)


def test_heartbeat_refreshes_runner_leases_and_host_and_reports_draining(db_session):
    runner = _runner(db_session, _run(db_session))
    [lease] = lease_gpus(db_session, runner.host_id, runner.id)
    _silence(db_session, runner)
    db_session.execute(update(Runner).where(Runner.id == runner.id).values(status="draining"))  # runners stop

    beat = heartbeat(db_session, runner.id, active_shards=1, shards_finished=2)

    db_session.refresh(lease)
    assert runner_state(beat) == "draining" and (beat.active_shards, beat.shards_finished) == (1, 2)
    assert lease.heartbeat_at == beat.heartbeat_at   # one DB clock for runner and leases


def test_a_runner_that_was_silent_knows_it_lost_its_claim(db_session):
    """The laptop-lid case: on wake the runner sees its own heartbeat is stale and exits."""
    runner = _runner(db_session, _run(db_session))
    assert lost_claim(db_session, runner.id) is False

    _silence(db_session, runner)

    assert lost_claim(db_session, runner.id) is True


# --- leases -------------------------------------------------------------------------------------


def test_two_runners_on_one_gpu_host_never_share_the_gpu(db_session):
    run = _run(db_session)
    a = _runner(db_session, run)
    b = _runner(db_session, run)

    [lease] = lease_gpus(db_session, a.host_id, a.id)
    assert lease.device == "0" and free_gpus(db_session, a.host_id) == 0
    assert lease_gpus(db_session, a.host_id, b.id) is None   # the only GPU is held

    release_leases(db_session, [lease])
    assert [l.device for l in lease_gpus(db_session, a.host_id, b.id)] == ["0"]


def test_a_multi_gpu_lease_is_all_or_nothing(db_session):
    run = _run(db_session)
    a = _runner(db_session, run, devices=("0", "1", "2"))
    b = _runner(db_session, run, devices=("0", "1", "2"))
    lease_gpus(db_session, a.host_id, a.id, n=2)

    assert lease_gpus(db_session, b.host_id, b.id, n=2) is None   # only one left: take nothing
    assert free_gpus(db_session, b.host_id) == 1
    assert [l.device for l in lease_gpus(db_session, b.host_id, b.id, n=1)] == ["2"]


def test_a_lease_bigger_than_the_host_fails_fast_and_a_negative_one_is_an_error(db_session):
    runner = _runner(db_session, _run(db_session), devices=("0",))

    assert lease_gpus(db_session, runner.host_id, runner.id, n=2) is None
    assert free_gpus(db_session, runner.host_id) == 1   # nothing was taken
    with pytest.raises(ValueError, match="cannot lease -1"):
        lease_gpus(db_session, runner.host_id, runner.id, n=-1)


def test_a_runner_without_a_run_cannot_claim(db_session):
    runner = _runner(db_session, _run(db_session))
    runner.run_id = None   # a row from older versions
    db_session.flush()

    with pytest.raises(ValueError, match="serves no run"):
        claim_next_shard(db_session, runner.id)


def test_a_cpu_run_needs_no_lease(db_session):
    runner = _runner(db_session, _run(db_session), host="laptop", devices=())

    assert lease_gpus(db_session, runner.host_id, runner.id, n=0) == []
    assert free_gpus(db_session, runner.host_id) == 0


def test_a_dead_runners_lease_is_expired_by_the_next_leaser(db_session):
    run = _run(db_session)
    dead = _runner(db_session, run)
    [stale] = lease_gpus(db_session, dead.host_id, dead.id)
    _silence(db_session, dead)
    alive = _runner(db_session, run)

    [fresh] = lease_gpus(db_session, dead.host_id, alive.id)

    db_session.refresh(stale)
    assert fresh.device == "0" and stale.released_at is not None


def test_the_db_refuses_a_second_open_lease_on_one_gpu(db_session):
    runner = _runner(db_session, _run(db_session))
    lease_gpus(db_session, runner.host_id, runner.id)

    with pytest.raises(IntegrityError, match="uq_compute_leases_open_device"), db_session.begin_nested():
        db_session.add(ComputeLease(host_id=runner.host_id, device="0", runner_id=runner.id))
        db_session.flush()


def test_stopping_a_runner_releases_its_leases(db_session):
    runner = _runner(db_session, _run(db_session))
    [lease] = lease_gpus(db_session, runner.host_id, runner.id)

    set_runner_status(db_session, runner.id, "stopped", exit_reason="sigterm")

    db_session.refresh(lease)
    assert lease.released_at is not None


# --- claims -------------------------------------------------------------------------------------


def test_claim_takes_its_runs_next_shard_by_index_and_records_it(db_session):
    run, other = _run(db_session, shards=2), _run(db_session)
    first, second = _shards(db_session, run)
    runner = _runner(db_session, run)
    leases = lease_gpus(db_session, runner.host_id, runner.id)

    claimed = claim_next_shard(db_session, runner.id, lease_ids=[l.id for l in leases])

    db_session.refresh(leases[0])
    assert claimed.id == first.id and (claimed.runner_id, claimed.attempt) == (runner.id, 1)
    assert leases[0].shard_id == first.id and runner.shards_claimed == 1
    claims = db_session.scalars(select(RunnerClaim).where(RunnerClaim.shard_id == first.id)).all()
    assert [(c.runner_id, c.outcome) for c in claims] == [(runner.id, None)]
    assert claim_next_shard(db_session, runner.id).id == second.id
    assert claim_next_shard(db_session, runner.id) is None   # the other run is not its run
    assert claimable_count(db_session, run_id=other.id) == 1


def test_claim_can_name_one_shard(db_session):
    run = _run(db_session, shards=3)
    runner = _runner(db_session, run)

    assert claim_next_shard(db_session, runner.id, shard_index=2).shard_index == 2
    assert claim_next_shard(db_session, runner.id, shard_index=2) is None   # taken by itself already


def test_the_db_refuses_two_shards_with_one_index_in_a_run(db_session):
    run = _run(db_session)

    with pytest.raises(IntegrityError, match="uq_run_shards_run_id_shard_index"), db_session.begin_nested():
        create_shard(db_session, run.id, shard_index=0)


def test_finished_shards_and_shards_with_a_live_owner_are_not_claimable(db_session):
    run = _run(db_session, shards=2)
    done, owned = _shards(db_session, run)
    set_shard_status(db_session, done.id, "succeeded")
    owner, other = _runner(db_session, run), _runner(db_session, run, host="lab-2")
    assert claimable_count(db_session, run_id=run.id) == 1
    claim_next_shard(db_session, owner.id)

    assert claim_next_shard(db_session, other.id) is None and claimable_count(db_session, run_id=run.id) == 0


def test_a_cancelled_runs_queued_shard_is_not_claimable(db_session):
    run = _run(db_session)
    run.status = "cancelled"   # `run cancel` before any runner took it
    db_session.flush()

    assert claim_next_shard(db_session, _runner(db_session, run).id) is None


def test_a_dead_owners_shard_is_taken_over_and_the_history_says_so(db_session):
    run = _run(db_session)
    [shard] = _shards(db_session, run)
    dead = _runner(db_session, run)
    old_leases = lease_gpus(db_session, dead.host_id, dead.id)
    claim_next_shard(db_session, dead.id, lease_ids=[l.id for l in old_leases])
    set_shard_status(db_session, shard.id, "running")
    _silence(db_session, dead)
    heir = _runner(db_session, run, host="lab-2")

    taken = claim_next_shard(db_session, heir.id)

    db_session.refresh(old_leases[0])
    assert taken.id == shard.id and taken.runner_id == heir.id and taken.attempt == 2
    assert old_leases[0].released_at is not None
    outcomes = db_session.scalars(
        select(RunnerClaim.outcome).where(RunnerClaim.shard_id == shard.id).order_by(RunnerClaim.claimed_at)
    ).all()
    assert outcomes == ["taken_over", None]


def test_finish_keeps_the_owner_and_release_hands_the_shard_back(db_session):
    run = _run(db_session, shards=2)
    finished, released = _shards(db_session, run)
    runner, other = _runner(db_session, run), _runner(db_session, run, host="lab-2")
    claim_next_shard(db_session, runner.id, shard_index=0)
    claim_next_shard(db_session, runner.id, shard_index=1)

    set_shard_status(db_session, finished.id, "succeeded")
    finish_claim(db_session, runner.id, finished.id)
    release_shard(db_session, runner.id, released.id)

    db_session.refresh(finished); db_session.refresh(released)
    assert finished.runner_id == runner.id and released.runner_id is None
    assert claim_next_shard(db_session, other.id).id == released.id


def test_the_view_and_the_code_define_claimable_the_same_way(db_session):
    """migration b7d2e5f1c3a8 created the view from a literal; protops_db.workloads keeps the same SQL."""
    defined = db_session.execute(text("SELECT pg_get_viewdef('claimable_shards'::regclass, true)")).scalar_one()
    normalise = lambda sql: re.sub(r"\W+", " ", sql).lower()

    h, m, s = map(int, re.search(r"'(\d+):(\d+):(\d+)'::interval", defined).groups())  # Postgres writes 00:00:30
    assert h * 3600 + m * 60 + s == RUNNER_ALIVE_S
    for clause in ("s.status", "s.runner_id is null", "rn.status", "rn.heartbeat_at", "s.shard_index",
                   "r.submitted_by", "r.status"):
        assert normalise(clause) in normalise(defined) and normalise(clause) in normalise(CLAIMABLE_SHARDS_SQL)
    assert "pool" not in normalise(defined)


def test_two_runners_racing_for_one_shard_never_both_get_it(db_engine):
    """Two transactions at once: FOR UPDATE SKIP LOCKED gives the shard to exactly one of them."""
    factory = make_session_factory(db_engine)
    tag = f"race-{uuid.uuid4().hex[:8]}"
    with factory() as setup:
        run = _run(setup)
        [shard] = _shards(setup, run)
        a = _runner(setup, run, host=f"{tag}-a")
        b = _runner(setup, run, host=f"{tag}-b")
        setup.commit()
        shard_id, run_id, a_id, b_id = shard.id, run.id, a.id, b.id
        host_ids = [a.host_id, b.host_id]
    first, second = factory(), factory()
    try:
        got_first = claim_next_shard(first, a_id)        # holds the row lock until commit
        got_second = claim_next_shard(second, b_id)      # skips the locked row
        first.commit(); second.commit()

        assert got_first is not None and got_first.id == shard_id
        assert got_second is None
    finally:
        first.close(); second.close()
        with factory() as cleanup:
            cleanup.execute(delete(RunnerClaim).where(RunnerClaim.shard_id == shard_id))
            cleanup.execute(delete(RunShard).where(RunShard.id == shard_id))
            cleanup.execute(delete(Runner).where(Runner.id.in_([a_id, b_id])))
            cleanup.execute(delete(Run).where(Run.id == run_id))
            cleanup.execute(delete(ComputeHost).where(ComputeHost.id.in_(host_ids)))
            cleanup.commit()


def test_a_shard_claimed_while_waiting_for_its_lock_is_not_claimed_again(db_session, monkeypatch):
    """The lost-update window: the query matched the shard on an old snapshot, but by the time
    its lock is held another runner owns it. The fresh re-check skips it."""
    run = _run(db_session)
    [shard] = _shards(db_session, run)
    first, second = _runner(db_session, run), _runner(db_session, run, host="lab-2")
    claim_next_shard(db_session, first.id)
    real_scalars = db_session.scalars
    stale = iter([shard])   # what an old snapshot returns once: the shard, unowned

    def scalars_from_an_old_snapshot(query, *args, **kwargs):
        result = real_scalars(query, *args, **kwargs)
        return type("Stale", (), {"first": lambda self: next(stale, None) or result.first()})()

    monkeypatch.setattr(db_session, "scalars", scalars_from_an_old_snapshot)
    assert claim_next_shard(db_session, second.id) is None
    db_session.refresh(shard)
    assert shard.runner_id == first.id


# --- roll-up ------------------------------------------------------------------------------------


def _shards_with(session, *statuses: str) -> list[RunShard]:
    shards = _shards(session, _run(session, shards=len(statuses)))
    for shard, status in zip(shards, statuses):
        if status != "queued":
            set_shard_status(session, shard.id, status, error_summary="boom" if status == "failed" else None)
    return shards


@pytest.mark.parametrize("statuses, expected", [
    (("queued", "queued"), "queued"),
    (("running", "queued"), "running"),
    (("succeeded", "queued"), "running"),       # partly done is running
    (("succeeded", "succeeded"), "succeeded"),
    (("succeeded", "cancelled"), "cancelled"),
    (("cancelled", "failed"), "failed"),        # failed beats cancelled beats succeeded
    (("cancelling", "running"), "cancelling"),
])
def test_run_status_is_the_roll_up_of_its_shards(db_session, statuses, expected):
    shards = _shards_with(db_session, *statuses)

    assert roll_up_run(db_session, shards[0].run_id).status == expected


def test_roll_up_sums_counts_and_names_the_failed_shard(db_session):
    shards = _shards_with(db_session, "running", "running")
    for shard, (processed, total) in zip(shards, [(3, 10), (5, 10)]):
        shard.processed_count, shard.produced_count, shard.total_expected = processed, processed, total
    set_shard_status(db_session, shards[0].id, "succeeded")
    set_shard_status(db_session, shards[1].id, "failed", error_summary="CUDA OOM")

    run = roll_up_run(db_session, shards[0].run_id)

    assert (run.processed_count, run.produced_count, run.total_expected) == (8, 8, 20)
    assert run.status == "failed" and run.error_summary == f"{shards[1].hid}: CUDA OOM"
    assert run.started_at is not None and run.finished_at is not None


def test_roll_up_leaves_a_run_cancelled_before_any_runner_took_it(db_session):
    run = _run(db_session)
    run.status = "cancelled"

    assert roll_up_run(db_session, run.id).status == "cancelled"


def test_a_terminal_shard_stays_terminal(db_session):
    [shard] = _shards(db_session, _run(db_session))
    set_shard_status(db_session, shard.id, "succeeded")

    with pytest.raises(ValueError, match="already succeeded"):
        set_shard_status(db_session, shard.id, "running")


def test_liveness_follows_the_db_clock_not_the_runners(db_session):
    """A runner on a machine whose clock is off is judged by the DB's time, like the view does."""
    runner = _runner(db_session, _run(db_session))
    db_now = db_session.execute(text("SELECT now()")).scalar_one()

    assert runner.heartbeat_at == db_now   # stamped by the DB, in this transaction
    assert runner_state(runner, db_now) == "alive"


def test_cancel_stops_at_once_only_when_nothing_started(db_session):
    untouched, started = _run(db_session), _run(db_session)
    [untouched_shard], [started_shard] = _shards(db_session, untouched), _shards(db_session, started)
    set_shard_status(db_session, started_shard.id, "running")
    roll_up_run(db_session, started.id)

    assert cancel_run(db_session, untouched.id).status == "cancelled" and untouched_shard.status == "cancelled"
    assert cancel_run(db_session, started.id).status == "cancelling" and started_shard.status == "cancelling"
    with pytest.raises(ValueError, match="already cancelled"):
        cancel_run(db_session, untouched.id)


# --- progress, restart, retry -----------------------------------------------------------


def test_shard_progress_rolls_up_into_the_run(db_session):
    from protops_db.workloads import update_shard_progress

    run = _run(db_session)
    [shard] = _shards(db_session, run)
    update_shard_progress(db_session, shard.id, processed_count=10, result_cursor="10", produced_count=12,
                          total_expected=20)

    roll_up_run(db_session, run.id)
    assert shard.result_cursor == "10"
    assert (run.processed_count, run.produced_count, run.total_expected) == (10, 12, 20)


def test_only_the_owner_may_write_a_page(db_session):
    from protops_db.workloads import lock_owned_shard

    run = _run(db_session)
    [shard] = _shards(db_session, run)
    owner, other = _runner(db_session, run), _runner(db_session, run)
    claim_next_shard(db_session, owner.id)

    assert lock_owned_shard(db_session, shard.id, owner.id) and not lock_owned_shard(db_session, shard.id, other.id)


def test_a_runner_whose_heartbeat_went_stale_writes_nothing_even_while_it_still_owns_the_shard(db_session):
    """A woken laptop: nobody took the shard over yet, but its claim may be lost, so it writes nothing."""
    from protops_db.workloads import lock_owned_shard

    run = _run(db_session)
    [shard] = _shards(db_session, run)
    runner = _runner(db_session, run)
    claim_next_shard(db_session, runner.id)
    _silence(db_session, runner)

    assert shard.runner_id == runner.id and not lock_owned_shard(db_session, shard.id, runner.id)


def _written(session, run: Run, item_number: str):
    """An output of input item `item_number`: a generated sequence and its score."""
    from protops_db import kinds
    from protops_db.models import RunInput, Score, SequenceRow
    from protops_db.runs import InputItem, add_run_inputs

    ref = SequenceRow.new_reference("MKT")
    session.add(ref)
    session.flush()
    [item] = add_run_inputs(session, run.id, [InputItem(item_number, ((kinds.SEQUENCE, ref.id),))])
    seq = SequenceRow.new_derived("MKV", run_id=run.id, input_item_id=item.id)
    session.add(seq)
    session.flush()
    session.add(Score(run_id=run.id, sequence_id=seq.id, input_item_id=item.id, metric="ll", value=-1.0))
    session.flush()


def test_restart_deletes_only_the_shards_outputs_and_resets_it(db_session):
    from protops_db.models import Score, SequenceRow
    from protops_db.workloads import restart_shard

    run = create_run(db_session, model_name="mock", model_version="0.1", task="score", params={})
    first = create_shard(db_session, run.id, shard_index=0, item_from=1, item_to=1)
    create_shard(db_session, run.id, shard_index=1, item_from=2, item_to=2)
    _written(db_session, run, "1")
    _written(db_session, run, "2")
    set_shard_status(db_session, first.id, "running")
    first.result_cursor, first.processed_count = "1", 1

    restarted = restart_shard(db_session, first.id)

    assert (restarted.status, restarted.result_cursor, restarted.processed_count, restarted.started_at) == (
        "queued", None, 0, None)
    outputs = db_session.scalars(select(SequenceRow).where(SequenceRow.run_id == run.id)).all()
    assert len(outputs) == 1   # shard 1's output stays
    assert db_session.scalar(select(func.count()).select_from(Score).where(Score.run_id == run.id)) == 1


def test_a_failed_shard_can_be_retried_and_reopens_its_run(db_session):
    from protops_db.workloads import retry_shard

    run = _run(db_session, shards=2)
    done, failed = _shards(db_session, run)
    set_shard_status(db_session, done.id, "succeeded")
    set_shard_status(db_session, failed.id, "failed", error_summary="boom")
    roll_up_run(db_session, run.id)
    assert run.status == "failed"

    retry_shard(db_session, run.id, 1)

    assert (failed.status, run.status, run.error_summary) == ("queued", "running", None)
    assert claim_next_shard(db_session, _runner(db_session, run).id).id == failed.id
    with pytest.raises(ValueError, match="only a failed shard"):
        retry_shard(db_session, run.id, 0)


# --- a lease follows its shard's model ------------------------------------------------------


def _dead_runner_mid_shard(session, devices=("0",)):
    """A runner that died while its shard ran on GPU 0 (its model may live on), and the shard."""
    run = _run(session)
    [shard] = _shards(session, run)
    dead = _runner(session, run, devices=devices)
    leases = lease_gpus(session, dead.host_id, dead.id)
    claim_next_shard(session, dead.id, lease_ids=[l.id for l in leases])
    set_shard_status(session, shard.id, "running")
    _silence(session, dead)
    return run, shard, dead, leases[0]


def test_a_stale_lease_stays_while_its_shard_is_unfinished(db_session):
    run, shard, dead, lease = _dead_runner_mid_shard(db_session)
    neighbour = _runner(db_session, _run(db_session))

    assert lease_gpus(db_session, dead.host_id, neighbour.id) is None   # GPU 0 may still run that model

    set_shard_status(db_session, shard.id, "failed")
    assert [l.device for l in lease_gpus(db_session, dead.host_id, neighbour.id)] == ["0"]   # now it's free


def test_takeover_on_the_same_host_moves_the_lease_with_the_shard(db_session):
    from protops_db.workloads import shard_leases

    run, shard, dead, old = _dead_runner_mid_shard(db_session)
    heir = _runner(db_session, run)

    taken = claim_next_shard(db_session, heir.id, takeover_only=True)   # no free GPU: takeover only

    db_session.refresh(old)
    assert taken.id == shard.id and (old.runner_id, old.released_at) == (heir.id, None)
    assert [l.id for l in shard_leases(db_session, shard.id)] == [old.id]


def test_takeover_with_a_fresh_lease_gives_the_fresh_one_back(db_session):
    from protops_db.workloads import shard_leases

    run, shard, dead, old = _dead_runner_mid_shard(db_session, devices=("0", "1"))
    heir = _runner(db_session, run, devices=("0", "1"))
    [fresh] = lease_gpus(db_session, dead.host_id, heir.id)

    claim_next_shard(db_session, heir.id, lease_ids=[fresh.id])

    db_session.refresh(fresh)
    assert fresh.device == "1" and fresh.released_at is not None
    assert [l.device for l in shard_leases(db_session, shard.id)] == ["0"]   # the model's own GPU


def test_takeover_from_another_host_releases_the_old_lease(db_session):
    run, shard, dead, old = _dead_runner_mid_shard(db_session)
    elsewhere = _runner(db_session, run, host="lab-2")

    claim_next_shard(db_session, elsewhere.id)

    db_session.refresh(old)
    assert old.released_at is not None


def test_a_stale_runner_is_not_beaten_back_to_life(db_session):
    from protops_db.workloads import heartbeat_unless_lost

    runner = _runner(db_session, _run(db_session))
    assert heartbeat_unless_lost(db_session, runner.id) is not None

    _silence(db_session, runner)

    assert heartbeat_unless_lost(db_session, runner.id) is None
    assert lost_claim(db_session, runner.id)   # still stale: nothing was refreshed


def test_fail_run_fails_the_run_and_stops_every_shard(db_session):
    run = _run(db_session, shards=3)
    first, started, done = _shards(db_session, run)
    set_shard_status(db_session, started.id, "running")
    set_shard_status(db_session, done.id, "succeeded")

    fail_run(db_session, run.id, "SHD-1: --prep keep_chains: not in the model's recipe")

    assert (run.status, run.error_summary) == ("failed", "SHD-1: --prep keep_chains: not in the model's recipe")
    assert (first.status, first.error_summary) == ("failed", "not started: SHD-1: --prep keep_chains: not in the "
                                                             "model's recipe")
    assert (started.status, done.status) == ("cancelling", "succeeded")   # its runner stops the model
    assert roll_up_run(db_session, run.id).status == "failed"            # and it stays failed


def test_a_run_whose_shards_all_sent_nothing_fails_one_that_sent_something_succeeds(db_session):
    nothing, some = _run(db_session, shards=2), _run(db_session, shards=2)
    for run, sent in ((nothing, (0, 0)), (some, (0, 2))):
        for shard, n in zip(_shards(db_session, run), sent):
            shard.prep = {"notes": {}, "skipped": [{"input": "SEQ-1", "step": "max_length", "reason": "…"}] * (n == 0),
                          "sent": n}
            set_shard_status(db_session, shard.id, "succeeded")

    assert roll_up_run(db_session, nothing.id).status == "failed"
    assert nothing.error_summary.startswith("bleaching left nothing to send: all 2 inputs were skipped")
    assert roll_up_run(db_session, some.id).status == "succeeded"
