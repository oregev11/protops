"""Shards, compute hosts, GPU leases and runners.

A run is split into `n_shards` shards at submit. **A runner serves one run**: it registers
the host it runs on, leases the GPUs the run needs (none for a CPU run), claims the next free
shard of *its* run and drives it. With `--n-parallel K` the parent spawns K child runners, each
doing the same. Everything here is a plain function over a caller-owned `Session`, and none of
them commit, like `protops_db.runs`.

    host = register_host(session, name="lab-1", devices=["0", "1"], gpu_type="A10G")
    runner = register_runner(session, host_id=host.id, run_id=run.id, started_by="alice")
    leases = lease_gpus(session, host.id, runner.id, n=1)     # None when not enough GPUs are free
    shard = claim_next_shard(session, runner.id, lease_ids=[l.id for l in leases])  # None: nothing left
    ...                                                       # start the model, run the orchestrator
    set_shard_status(session, shard.id, "succeeded"); roll_up_run(session, shard.run_id)
    finish_claim(session, runner.id, shard.id); release_leases(session, leases)

**Alive** means a heartbeat newer than `RUNNER_ALIVE_S`, for runners and leases alike. Heartbeats
and the stale cut-off use the **DB's clock** (`now()`), never the runner machine's: runners on a lab
box or a cloud VM may be seconds off, and the `claimable_shards` view judges them by the DB's time. A shard is
**claimable** when it and its run are unfinished and it has no owner, or an owner that is stopped or silent: the
`claimable_shards` view, the one rule `claim_next_shard` and `run status` both read.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy import Integer as Integer_, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from protops_db.models import (
    CLAIM_OUTCOMES,
    RUN_STATUSES,
    RUNNER_STATUSES,
    TERMINAL_RUN_STATUSES,
    ComputeHost,
    ComputeLease,
    Run,
    RunInput,
    RunShard,
    Runner,
    RunnerClaim,
    Score,
    SequenceRow,
    Structure,
)

# A runner heartbeats every few seconds; silent this long, it is dead and its leases and
# claims are up for grabs. The `claimable_shards` view (migration b7d2e5f1c3a8) uses the same number.
RUNNER_ALIVE_S = 30

# What `claimable_shards` selects: kept here so the view and the code are read side by side.
CLAIMABLE_SHARDS_SQL = f"""
    SELECT s.id, s.hid, s.run_id, s.shard_index, r.submitted_by, s.status, s.created_at
      FROM run_shards s
      JOIN runs r ON r.id = s.run_id
      LEFT JOIN runners rn ON rn.id = s.runner_id
     WHERE s.status IN ('queued', 'running', 'cancelling')
       AND r.status IN ('queued', 'running', 'cancelling')   -- a run cancelled before any runner took it
       AND (s.runner_id IS NULL
            OR rn.status = 'stopped'
            OR rn.heartbeat_at < now() - interval '{RUNNER_ALIVE_S} seconds')
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stale_before():
    """The DB-side cut-off: a heartbeat older than this is dead (the view's own rule)."""
    return func.now() - timedelta(seconds=RUNNER_ALIVE_S)


# --- shards -------------------------------------------------------------------------------------


def create_shard(
    session: Session, run_id: uuid.UUID, *, shard_index: int,
    item_from: int | None = None, item_to: int | None = None, count: int | None = None, seed: int | None = None,
) -> RunShard:
    """Add the run's `queued` shard number `shard_index` (flushed, so its `hid` is set). With no
    range it covers all the run's items, as a one-shard run's only shard does.

    Example:
        >>> create_shard(session, run.id, shard_index=0).hid
        'SHD-1'
    """
    shard = RunShard(run_id=run_id, shard_index=shard_index,
                     item_from=item_from, item_to=item_to, count=count, seed=seed,
                     status="queued", processed_count=0, produced_count=0, attempt=0)
    session.add(shard)
    session.flush()
    return shard


def set_shard_status(session: Session, shard_id: uuid.UUID, status: str, *, error_summary: str | None = None) -> RunShard:
    """Move a shard to `status`: `started_at` on its first `running`, `finished_at` on a terminal
    status. A terminal shard stays put (raises `ValueError`). Call `roll_up_run` after.

    Example:
        >>> set_shard_status(session, shard.id, "running").started_at is not None
        True
    """
    if status not in RUN_STATUSES:
        raise ValueError(f"unknown shard status {status!r}; expected one of {RUN_STATUSES}")
    shard = session.get(RunShard, shard_id)
    if shard.status in TERMINAL_RUN_STATUSES:
        raise ValueError(f"shard {shard.hid} is already {shard.status}")
    shard.status = status
    if status == "running" and shard.started_at is None:
        shard.started_at = _now()
    if status in TERMINAL_RUN_STATUSES:
        shard.finished_at = _now()
    if error_summary is not None:
        shard.error_summary = error_summary
    session.flush()
    return shard


def update_shard_progress(
    session: Session, shard_id: uuid.UUID, *, processed_count: int, result_cursor: str,
    produced_count: int, total_expected: int | None,
) -> RunShard:
    """Record one poll's progress on the shard: what was written (`processed_count`, the cursor
    to resume from) and what the model reports (`produced_count`, `total_expected`). Call
    `roll_up_run` after, so the run shows the sum.

    Example:
        >>> update_shard_progress(session, shard.id, processed_count=500, result_cursor="500",
        ...                       produced_count=620, total_expected=1000).result_cursor
        '500'
    """
    shard = session.get(RunShard, shard_id)
    shard.processed_count, shard.result_cursor = processed_count, result_cursor
    shard.produced_count, shard.total_expected = produced_count, total_expected
    shard.updated_at = _now()
    session.flush()
    return shard


def lock_owned_shard(session: Session, shard_id: uuid.UUID, runner_id: uuid.UUID | None) -> bool:
    """Lock the shard row for this transaction and say whether `runner_id` may still write to it
    (always True without a runner). The orchestrator calls it before writing a page. False when
    the shard was taken over, **or** when the runner's own heartbeat went stale (`lost_claim`): a
    runner frozen past `RUNNER_ALIVE_S` (a laptop lid) may have been taken over by now, so once it
    wakes it writes nothing more, even before its heartbeat thread notices.
    Exactly-once never depended on it; the rule "a woken runner writes nothing" does.

    Example:
        >>> lock_owned_shard(session, shard.id, runner.id)
        True
    """
    owner = session.scalar(select(RunShard.runner_id).where(RunShard.id == shard_id).with_for_update())
    return runner_id is None or (owner == runner_id and not lost_claim(session, runner_id))


def restart_shard(session: Session, shard_id: uuid.UUID) -> RunShard:
    """Start the shard over (decision "a"): delete the outputs it already wrote and reset
    its progress, so a fresh model can redo its items and every item is still written once.

    For a takeover with no model left to adopt (another machine, or the container is gone) and
    for re-running a failed shard (`runner run --shard i`): a new model knows nothing of the old
    one's cursor. Deletes the scores, generated structures and generated sequences of the shard's
    input items (in that order, children first); stored structure files are left in storage.
    The shard goes back to `queued` with no endpoint, cursor or counts. Flushed, not committed.

    Example:
        >>> restart_shard(session, shard.id).status
        'queued'
    """
    shard = session.get(RunShard, shard_id)
    items = select(RunInput.id).where(RunInput.run_id == shard.run_id)
    if shard.item_from is not None:
        number = func.cast(RunInput.item, Integer_)
        items = items.where(number.between(shard.item_from, shard.item_to))
    for model in (Score, Structure, SequenceRow):  # scores point at sequences and structures
        session.execute(delete(model).where(model.run_id == shard.run_id, model.input_item_id.in_(items)))
    shard.status, shard.model_endpoint, shard.result_cursor = "queued", None, None
    shard.processed_count = shard.produced_count = 0
    shard.total_expected = shard.started_at = shard.finished_at = shard.error_summary = None
    shard.prep = None  # it bleaches again when it starts
    shard.updated_at = _now()
    session.flush()
    return shard


def retry_shard(session: Session, run_id: uuid.UUID, shard_index: int) -> RunShard:
    """Make a failed shard runnable again (`runner run --run RUN-n --shard i`): restart it
    (`restart_shard`: its partial outputs go) and reopen its run, which rolls up from its shards
    again. Raises `ValueError` unless the shard exists and is `failed`. Flushed, not committed.

    Example:
        >>> retry_shard(session, run.id, 2).status
        'queued'
    """
    shard = session.scalars(select(RunShard).where(RunShard.run_id == run_id, RunShard.shard_index == shard_index)
                            ).one_or_none()
    if shard is None:
        raise ValueError(f"the run has no shard {shard_index}")
    if shard.status != "failed":
        raise ValueError(f"shard {shard_index} ({shard.hid}) is {shard.status}; only a failed shard is re-run")
    restart_shard(session, shard.id)
    run = session.get(Run, run_id)
    run.status, run.finished_at, run.error_summary = "queued", None, None
    roll_up_run(session, run_id)
    return shard


def _rolled_up_status(statuses: list[str], current: str) -> str:
    if statuses and all(s in TERMINAL_RUN_STATUSES for s in statuses):
        return next(s for s in ("failed", "cancelled", "succeeded") if s in statuses)
    if "cancelling" in statuses or current == "cancelling":
        return "cancelling"
    if any(s != "queued" for s in statuses):
        return "running"
    return "queued"


def _sent_nothing(shards: list[RunShard]) -> bool:
    """Every shard bleached its items and none was left to send (the run
    fails only when nothing at all was sent). A run without inputs records no shard `prep`."""
    return all(s.prep is not None for s in shards) and sum(s.prep.get("sent", 0) for s in shards) == 0


def fail_run(session: Session, run_id: uuid.UUID, summary: str) -> Run:
    """Fail the whole run for a reason every shard would hit (a `--prep` override its
    model's recipe rejects, a `--model-endpoint` that no longer serves the pinned model). Its
    shards stop too: an unstarted one is `failed` without starting, a started one goes
    `cancelling` (its runner stops its model). Flushed, not committed.

    Example:
        >>> fail_run(session, run.id, "--prep keep_chains: not in the model's recipe").status
        'failed'
    """
    run = session.get(Run, run_id, with_for_update={"key_share": True}, populate_existing=True)
    for shard in session.scalars(select(RunShard).where(RunShard.run_id == run_id)):
        if shard.status == "queued":
            set_shard_status(session, shard.id, "failed", error_summary=f"not started: {summary}")
        elif shard.status not in TERMINAL_RUN_STATUSES:
            set_shard_status(session, shard.id, "cancelling")
    if run.status not in TERMINAL_RUN_STATUSES:
        run.status, run.error_summary, run.finished_at = "failed", summary, _now()
    run.updated_at = _now()
    session.flush()
    return run


def roll_up_run(session: Session, run_id: uuid.UUID) -> Run:
    """Recompute the run's status, counts and times from its shards: the run is what
    its shards add up to. Failed beats cancelled beats succeeded once every shard is done; one
    started shard makes the run `running`. A run already terminal (e.g. cancelled before any
    runner took it) keeps its status. Locks the run row until the caller commits, so concurrent
    roll-ups of one run (parallel shards) serialize. Flushed, not committed.

    Example:
        >>> roll_up_run(session, run.id).status
        'running'
    """
    # Lock the run first: two runners finishing shards of one run at once must roll up one after
    # the other, each reading the other's committed shard, or the last writer keeps a stale status.
    # Flush before the reload, so this session's own pending changes survive it. NO KEY UPDATE:
    # writing a shard holds KEY SHARE on its run (the FK), which a plain FOR UPDATE would deadlock on.
    session.flush()
    run = session.get(Run, run_id, with_for_update={"key_share": True}, populate_existing=True)
    shards = list(session.scalars(select(RunShard).where(RunShard.run_id == run_id).order_by(RunShard.handle)
                                  .execution_options(populate_existing=True)))
    if not shards:
        return run
    run.processed_count = sum(s.processed_count for s in shards)
    run.produced_count = sum(s.produced_count for s in shards)
    totals = [s.total_expected for s in shards]
    run.total_expected = None if None in totals else sum(totals)
    starts = [s.started_at for s in shards if s.started_at is not None]
    if starts and run.started_at is None:
        run.started_at = min(starts)
    if run.status not in TERMINAL_RUN_STATUSES:
        run.status = _rolled_up_status([s.status for s in shards], run.status)
        if run.status == "succeeded" and _sent_nothing(shards):
            run.status = "failed"
            skipped = sum(len(s.prep.get("skipped") or []) for s in shards)
            run.error_summary = f"bleaching left nothing to send: all {skipped} inputs were skipped (protops run result)"
        if run.status in TERMINAL_RUN_STATUSES:
            run.finished_at = max(s.finished_at or _now() for s in shards)
            failed = next((s for s in shards if s.status == "failed" and s.error_summary), None)
            if failed is not None and run.error_summary is None:
                run.error_summary = f"{failed.hid}: {failed.error_summary}"
    run.updated_at = _now()
    session.flush()
    return run


def cancel_run(session: Session, run_id: uuid.UUID) -> Run:
    """Cancel a run. Nothing started yet (every shard `queued`, no owner): the run and its
    shards go straight to `cancelled`, since no model needs stopping. Otherwise the run goes
    `cancelling` and whoever drives each shard stops its model. Raises `ValueError` once the run
    is terminal. Flushed, not committed.

    Example:
        >>> cancel_run(session, queued_run.id).status
        'cancelled'
    """
    run = session.get(Run, run_id)
    if run.status in TERMINAL_RUN_STATUSES:
        raise ValueError(f"{run.hid} is already {run.status}")
    shards = list(session.scalars(select(RunShard).where(RunShard.run_id == run_id)))
    untouched = run.status == "queued" and all(s.status == "queued" and s.runner_id is None for s in shards)
    for shard in shards:
        if shard.status not in TERMINAL_RUN_STATUSES:
            set_shard_status(session, shard.id, "cancelled" if untouched else "cancelling")
    run.status = "cancelled" if untouched else "cancelling"
    if untouched:
        run.finished_at = _now()
    session.flush()
    return run


# --- compute hosts and leases -------------------------------------------------------------------


def register_host(
    session: Session, *, name: str, devices: list[str], gpu_type: str | None = None, launcher: str = "local",
    launch_ref: str | None = None, instance_type: str | None = None, spot: bool = False,
    usd_per_hour: float | None = None,
) -> ComputeHost:
    """The live host called `name`, created on first use and refreshed after (GPUs, last seen):
    every runner on a machine shares one row. `devices` are its GPUs, `['0', '1']`, or `[]` on a
    CPU-only host.

    Example:
        >>> register_host(session, name="lab-1", devices=["0", "1"], gpu_type="A10G").hid
        'HST-1'
    """
    # Two runners starting at once on one machine: the live-name unique index lets exactly one
    # INSERT through, and both then read the same row.
    session.execute(
        insert(ComputeHost)
        .values(id=uuid.uuid4(), name=name, launcher=launcher, launch_ref=launch_ref,
                instance_type=instance_type, spot=spot, usd_per_hour=usd_per_hour, devices=list(devices),
                gpu_type=gpu_type, status="healthy", started_at=func.now(), last_seen_at=func.now())
        .on_conflict_do_nothing(index_elements=["name"], index_where=ComputeHost.status != "terminated")
    )
    host = session.scalars(
        select(ComputeHost).where(ComputeHost.name == name, ComputeHost.status != "terminated")
    ).one()
    host.devices = list(devices)
    host.gpu_type = gpu_type
    host.status = "healthy"
    host.last_seen_at = func.now()
    session.flush()
    return host


def _holds_unfinished_shard():
    """True for a lease whose shard is unfinished: its model may still be running on that GPU,
    so the lease must stay open whatever happens to its runner."""
    return (select(RunShard.id)
            .where(RunShard.id == ComputeLease.shard_id, RunShard.status.not_in(TERMINAL_RUN_STATUSES))
            .exists())


def _expire_stale_leases(session: Session, host_id: uuid.UUID) -> None:
    """Release the host's open leases whose runner went silent, so their GPUs are free again;
    except a lease of an unfinished shard, whose model may still run there: it stays until a
    runner takes the shard over (the lease moves with it) or the shard ends."""
    session.execute(
        update(ComputeLease)
        .where(ComputeLease.host_id == host_id, ComputeLease.released_at.is_(None),
               ComputeLease.heartbeat_at < _stale_before(), ~_holds_unfinished_shard())
        .values(released_at=func.now())
    )


def shard_leases(session: Session, shard_id: uuid.UUID) -> list[ComputeLease]:
    """The open leases of a shard: the GPUs its model runs on, in device order.

    Example:
        >>> [lease.device for lease in shard_leases(session, shard.id)]
        ['0']
    """
    return list(session.scalars(select(ComputeLease).where(
        ComputeLease.shard_id == shard_id, ComputeLease.released_at.is_(None)).order_by(ComputeLease.device)))


def free_gpus(session: Session, host_id: uuid.UUID) -> int:
    """How many of the host's GPUs no live lease holds: what `--n-parallel` checks before
    spawning children. Expires stale leases first. Flushed.

    Example:
        >>> free_gpus(session, host.id)
        2
    """
    _expire_stale_leases(session, host_id)
    host = session.get(ComputeHost, host_id)
    held = session.scalar(select(func.count()).select_from(ComputeLease).where(
        ComputeLease.host_id == host_id, ComputeLease.released_at.is_(None),
        ComputeLease.device.in_(host.devices)))
    return len(host.devices) - held


def gpu_holders(session: Session, host_id: uuid.UUID) -> str:
    """Who holds this host's GPUs now, for the "no free GPU" message: one entry per
    leased GPU, `GPU0 RNR-8 (alice, RUN-8)`, in device order; `none` when nothing is leased.

    Example:
        >>> gpu_holders(session, host.id)
        'GPU0 RNR-8 (alice, RUN-8), GPU1 RNR-9 (dana, RUN-9)'
    """
    host = session.get(ComputeHost, host_id)
    rows = session.execute(
        select(ComputeLease.device, Runner, Run)
        .join(Runner, Runner.id == ComputeLease.runner_id).join(Run, Run.id == Runner.run_id)
        .where(ComputeLease.host_id == host_id, ComputeLease.released_at.is_(None),
               ComputeLease.device.in_(host.devices))
    ).all()
    held = sorted(rows, key=lambda row: (len(row[0]), row[0]))   # numeric device order: GPU2 before GPU10
    return ", ".join(f"GPU{device} {runner.hid} ({runner.started_by or 'unknown'}, {run.hid})"
                     for device, runner, run in held) or "none"


def inheritable_gpus(session: Session, host_id: uuid.UUID, run_id: uuid.UUID) -> int:
    """How many of the host's leased GPUs a runner of `run_id` could take over with a shard: open
    leases held by that run's claimable shards (their runner died, the model may still run there).

    Example:
        >>> inheritable_gpus(session, host.id, run.id)    # a killed runner's GPU, on this machine
        1
    """
    claimable = select(text("id")).select_from(text("claimable_shards")).where(text("run_id = :run_id"))
    return session.scalar(
        select(func.count()).select_from(ComputeLease)
        .where(ComputeLease.host_id == host_id, ComputeLease.released_at.is_(None),
               ComputeLease.shard_id.in_(claimable)),
        {"run_id": run_id},
    )


def lease_gpus(session: Session, host_id: uuid.UUID, runner_id: uuid.UUID, n: int = 1) -> list[ComputeLease] | None:
    """Take `n` free GPUs of the host for `runner_id`, all or nothing: None (and nothing held)
    when fewer than `n` are free. `n=0` (a CPU run) returns `[]`. The GPU *type* is the caller's
    to check against `host.gpu_type` first: a host has one GPU type in v1.

    Stale leases (their runner died) are released first. Each GPU is taken with an
    `INSERT … ON CONFLICT DO NOTHING` against the open-lease unique index, so two runners can
    never hold the same GPU, whatever the timing. Flushed.

    Example:
        >>> [lease.device for lease in lease_gpus(session, host.id, runner.id, n=2)]
        ['0', '1']
    """
    if n < 0:
        raise ValueError(f"cannot lease {n} GPUs")
    if n == 0:
        return []
    host = session.get(ComputeHost, host_id)
    if n > len(host.devices):
        return None  # can never fit on this host
    _expire_stale_leases(session, host_id)
    leases: list[ComputeLease] = []
    for device in host.devices:
        lease_id = session.scalar(
            insert(ComputeLease)
            .values(id=uuid.uuid4(), host_id=host_id, device=device, runner_id=runner_id,
                    leased_at=func.now(), heartbeat_at=func.now())
            .on_conflict_do_nothing(index_elements=["host_id", "device"],
                                    index_where=ComputeLease.released_at.is_(None))
            .returning(ComputeLease.id)
        )
        if lease_id is not None:
            leases.append(session.get(ComputeLease, lease_id))
            if len(leases) == n:
                return leases
    release_leases(session, leases)  # not enough: give back what we took
    return None


def release_leases(session: Session, leases: list[ComputeLease]) -> None:
    """Give the GPUs back (idempotent): the rows stay as lease history.

    Example:
        >>> release_leases(session, leases)
    """
    ids = [lease.id for lease in leases]
    if ids:
        session.execute(
            update(ComputeLease).where(ComputeLease.id.in_(ids), ComputeLease.released_at.is_(None))
            .values(released_at=_now())
        )
    session.flush()


# --- runners ------------------------------------------------------------------------------------


def register_runner(
    session: Session, *, host_id: uuid.UUID, run_id: uuid.UUID, parent_id: uuid.UUID | None = None,
    started_by: str | None = None, git_sha: str | None = None, launcher: str = "manual",
    launch_ref: str | None = None, runner_id: uuid.UUID | None = None, image: str | None = None,
) -> Runner:
    """Add a `running` runner for the run `run_id`, with a fresh heartbeat (flushed, so its `hid`
    is set). `parent_id` makes it a child of a `--n-parallel` parent. `runner_id` lets the runner
    choose its own id, so a registration repeated after a lost response can be recognised.

    Example:
        >>> register_runner(session, host_id=host.id, run_id=run.id, started_by="alice").hid
        'RNR-1'
    """
    runner = Runner(**({"id": runner_id} if runner_id else {}), host_id=host_id, run_id=run_id, parent_id=parent_id,
                    started_by=started_by, git_sha=git_sha, image=image, launcher=launcher, launch_ref=launch_ref,
                    status="running", shards_claimed=0, shards_finished=0, active_shards=0,
                    started_at=func.now(), heartbeat_at=func.now())
    session.add(runner)
    session.flush()
    return runner


def heartbeat(
    session: Session, runner_id: uuid.UUID, *, active_shards: int | None = None, shards_finished: int | None = None,
) -> Runner:
    """Stamp the runner, its open leases and its host alive now, and update its counters. Returns
    the row, so the caller sees a `draining` set from elsewhere (`protops runners stop`).

    Example:
        >>> heartbeat(session, runner.id, active_shards=1).status
        'running'
    """
    now = func.now()
    runner = session.get(Runner, runner_id, populate_existing=True)
    runner.heartbeat_at = now
    if active_shards is not None:
        runner.active_shards = active_shards
    if shards_finished is not None:
        runner.shards_finished = shards_finished
    session.execute(
        update(ComputeLease).where(ComputeLease.runner_id == runner_id, ComputeLease.released_at.is_(None))
        .values(heartbeat_at=now)
    )
    session.execute(update(ComputeHost).where(ComputeHost.id == runner.host_id).values(last_seen_at=now))
    session.flush()
    return runner


def heartbeat_unless_lost(
    session: Session, runner_id: uuid.UUID, *, active_shards: int | None = None, shards_finished: int | None = None,
) -> Runner | None:
    """`heartbeat`, unless the runner's own heartbeat is already stale (`lost_claim`): then None,
    and nothing is refreshed. The runner row is locked for the check and the beat, so going stale
    can't slip in between and be papered over by the beat.

    Example:
        >>> heartbeat_unless_lost(session, runner.id, active_shards=1).status
        'running'
    """
    stale = session.scalar(select(Runner.heartbeat_at < _stale_before()).where(Runner.id == runner_id)
                           .with_for_update())
    if stale:
        return None
    return heartbeat(session, runner_id, active_shards=active_shards, shards_finished=shards_finished)


def set_runner_status(
    session: Session, runner_id: uuid.UUID, status: str, *,
    exit_reason: str | None = None, last_error: str | None = None,
) -> Runner:
    """Move the runner to `status`; `stopped` also stamps `stopped_at` and `exit_reason` and
    releases its open leases, except those of unfinished shards (handed back with their model
    still running), which stay with the shard until it is taken over or ends.

    Example:
        >>> set_runner_status(session, runner.id, "stopped", exit_reason="done").stopped_at is not None
        True
    """
    if status not in RUNNER_STATUSES:
        raise ValueError(f"unknown runner status {status!r}; expected one of {RUNNER_STATUSES}")
    runner = session.get(Runner, runner_id)
    runner.status = status
    if status == "stopped":
        runner.stopped_at = _now()
        runner.exit_reason = exit_reason
        runner.active_shards = 0
        session.execute(
            update(ComputeLease).where(ComputeLease.runner_id == runner_id, ComputeLease.released_at.is_(None),
                                       ~_holds_unfinished_shard())
            .values(released_at=func.now())
        )
    if last_error is not None:
        runner.last_error = last_error
    session.flush()
    return runner


def record_error(session: Session, runner_id: uuid.UUID, error: str) -> None:
    """Note the latest shard failure on the runner (`last_error`), leaving its status alone.

    Example:
        >>> record_error(session, runner.id, "SHD-7: model exploded")
    """
    session.execute(update(Runner).where(Runner.id == runner_id).values(last_error=error))
    session.flush()


def runner_state(runner: Runner, now: datetime | None = None) -> str:
    """`alive`, `holding` (keeping a failed shard's model for inspection, `--hold-on-failure`),
    `draining`, `dead` (running or draining, but silent past `RUNNER_ALIVE_S`) or `stopped`.
    For display: `now` defaults to this machine's clock; pass the DB's (`SELECT now()`) to judge
    a runner exactly as `claimable_shards` does.

    Example:
        >>> runner_state(runner)
        'alive'
    """
    if runner.status == "stopped":
        return "stopped"
    now = now or _now()
    if runner.heartbeat_at < now - timedelta(seconds=RUNNER_ALIVE_S):
        return "dead"
    if runner.holding_until is not None and runner.holding_until > now:
        return "holding"
    return "draining" if runner.status == "draining" else "alive"


def live_runners(session: Session, run_id: uuid.UUID | None = None) -> list[Runner]:
    """Runners that are running (not draining or stopped) with a fresh heartbeat, oldest first;
    with `run_id`, only those serving that run.

    Example:
        >>> [r.hid for r in live_runners(session, run_id=run.id)]
        ['RNR-1']
    """
    query = (select(Runner).where(Runner.status == "running", Runner.heartbeat_at >= _stale_before())
             .order_by(Runner.handle))
    if run_id is not None:
        query = query.where(Runner.run_id == run_id)
    return list(session.scalars(query))


def lost_claim(session: Session, runner_id: uuid.UUID) -> bool:
    """True when the runner's own heartbeat is stale on the DB clock: it was silent long enough
    (a laptop asleep) that its shard may have been taken over. Such a runner stops its model and
    exits with `lost_claim` instead of continuing. Check it before the next heartbeat.

    Example:
        >>> lost_claim(session, runner.id)
        False
    """
    return bool(session.scalar(
        select(Runner.heartbeat_at < _stale_before()).where(Runner.id == runner_id)))


def list_runners(session: Session, run_id: uuid.UUID | None = None, alive: bool = False) -> list[Runner]:
    """Runners, newest first; with `run_id` only those serving that run, with `alive` only those
    that are neither stopped nor silent (`runner_state`).

    Example:
        >>> [r.hid for r in list_runners(session, run_id=run.id, alive=True)]
        ['RNR-5']
    """
    query = select(Runner).order_by(Runner.handle.desc())
    if run_id is not None:
        query = query.where(Runner.run_id == run_id)
    runners = list(session.scalars(query))
    if not alive:
        return runners
    now = db_now(session)
    return [r for r in runners if runner_state(r, now) in ("alive", "draining")]


def runner_shards(session: Session, runner_id: uuid.UUID) -> list[RunShard]:
    """The unfinished shards a runner holds now, oldest first.

    Example:
        >>> [s.hid for s in runner_shards(session, runner.id)]
        ['SHD-7']
    """
    return list(session.scalars(
        select(RunShard).where(RunShard.runner_id == runner_id, RunShard.status.not_in(TERMINAL_RUN_STATUSES))
        .order_by(RunShard.handle)
    ))


def stop_runner(session: Session, runner_id: uuid.UUID, now: bool = False) -> list[RunShard]:
    """`protops runners stop`: the runner and its `--n-parallel` children drain (claim nothing new,
    finish what they hold, exit `stopped`). `now` also hands their shards back at once: the
    ownership check in each page transaction makes them stop writing, another runner resumes them
    from their cursor, and their models stay adoptable. Returns the shards handed back. Flushed,
    not committed.

    Example:
        >>> [s.hid for s in stop_runner(session, runner.id, now=True)]
        ['SHD-7']
    """
    family = [session.get(Runner, runner_id),
              *session.scalars(select(Runner).where(Runner.parent_id == runner_id).order_by(Runner.handle))]
    handed_back = []
    for runner in family:
        if runner.status == "running":
            runner.status = "draining"
        if now:
            runner.holding_until = None   # --now also ends a hold: the runner stops the model
            for shard in runner_shards(session, runner.id):
                release_shard(session, runner.id, shard.id)
                handed_back.append(shard)
    session.flush()
    return handed_back


def end_holds(session: Session, run_id: uuid.UUID) -> list[Runner]:
    """End every `--hold-on-failure` hold on the run's failed shards (`run cancel` on a run that's
    already over): their runners stop the held models at their next look. Returns them.
    Flushed, not committed.

    Example:
        >>> [r.hid for r in end_holds(session, run.id)]
        ['RNR-5']
    """
    holding = list(session.scalars(select(Runner).where(Runner.run_id == run_id, Runner.holding_until.is_not(None))))
    for runner in holding:
        runner.holding_until = None
    session.flush()
    return holding


def db_now(session: Session) -> datetime:
    """The DB's clock, the one liveness is judged by (`runner_state(runner, db_now(session))`)."""
    return session.scalar(select(func.now()))


# --- claims -------------------------------------------------------------------------------------


def claimable_count(session: Session, run_id: uuid.UUID | None = None) -> int:
    """How many shards a runner could claim right now (the `claimable_shards` view), of `run_id`
    or of every run.

    Example:
        >>> claimable_count(session, run_id=run.id)
        3
    """
    sql = "SELECT count(*) FROM claimable_shards" + (" WHERE run_id = :run_id" if run_id is not None else "")
    return session.execute(text(sql), {"run_id": run_id} if run_id is not None else {}).scalar_one()


def claim_next_shard(
    session: Session, runner_id: uuid.UUID, *, shard_index: int | None = None, lease_ids: Sequence[uuid.UUID] = (),
    takeover_only: bool = False,
) -> RunShard | None:
    """Take the lowest-numbered claimable shard of the runner's own run for it, or None.

    `shard_index` narrows to one shard (`--shard i`). The shard row is locked with
    `FOR UPDATE SKIP LOCKED`, so two runners never take the same shard. The new claim is
    recorded, `attempt` counted, and `lease_ids` (the GPUs this runner leased, none for a CPU
    run) pointed at the shard.

    A shard whose owner died is taken over: that owner's open claim closes as `taken_over`. Its
    **leases follow the shard** when they are on this runner's host (the model may still be
    running on those GPUs): the new runner holds them, and the fresh `lease_ids` it brought are
    given back. Leases on another host are released. `takeover_only` (a runner with no free
    GPU) claims only such shards, whose GPUs it can take over. See `shard_leases` for what the
    shard holds afterwards. Flushed, not committed.

    Example:
        >>> claim_next_shard(session, runner.id, lease_ids=[lease.id]).hid
        'SHD-7'
    """
    runner = session.get(Runner, runner_id)
    if runner.run_id is None:
        raise ValueError(f"{runner.hid} serves no run; runners are registered for one run")
    query = (
        select(RunShard)
        .where(RunShard.run_id == runner.run_id)
        .where(RunShard.id.in_(select(text("id")).select_from(text("claimable_shards"))))
        .order_by(RunShard.shard_index)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if shard_index is not None:
        query = query.where(RunShard.shard_index == shard_index)
    if takeover_only:
        on_my_host = select(ComputeLease.shard_id).where(ComputeLease.host_id == runner.host_id,
                                                         ComputeLease.released_at.is_(None))
        query = query.where(RunShard.id.in_(on_my_host))
    shard = _lock_next(session, query)
    if shard is None:
        return None
    now = _now()
    if shard.runner_id is not None:  # its owner died or stopped: close that claim, so history shows the takeover
        _close_claim(session, shard.runner_id, shard.id, "taken_over")
    if _take_over_leases(session, shard, runner):  # its model's GPUs come with it: give the fresh ones back
        release_leases(session, [session.get(ComputeLease, lease_id) for lease_id in lease_ids])
    elif lease_ids:
        session.execute(update(ComputeLease).where(ComputeLease.id.in_(list(lease_ids))).values(shard_id=shard.id))
    shard.runner_id = runner_id
    shard.attempt += 1
    session.add(RunnerClaim(runner_id=runner_id, shard_id=shard.id, claimed_at=now))
    session.execute(update(Runner).where(Runner.id == runner_id).values(shards_claimed=Runner.shards_claimed + 1))
    session.flush()
    return shard


def _take_over_leases(session: Session, shard: RunShard, runner: Runner) -> bool:
    """Move the shard's open leases on the runner's host to the runner (its model may still run on
    those GPUs) and release any on other hosts. True when the shard came with GPUs here."""
    held = shard_leases(session, shard.id)
    here = [lease for lease in held if lease.host_id == runner.host_id]
    for lease in held:
        if lease.host_id == runner.host_id:
            lease.runner_id, lease.heartbeat_at = runner.id, func.now()
        else:
            lease.released_at = func.now()
    session.flush()
    return bool(here)


def _lock_next(session: Session, query) -> RunShard | None:
    """Lock the first shard `query` finds that is *still* claimable once locked, or None.

    Why the second look: under READ COMMITTED, a shard another runner claimed and committed
    while this statement waited is re-checked by Postgres against its new row version only;
    the view's own scan of `run_shards` still sees the old snapshot (no owner), so the row would
    pass. A fresh statement after the lock sees that commit, so the shard is skipped instead of
    claimed twice.
    """
    while (shard := session.scalars(query).first()) is not None:
        session.refresh(shard)  # the committed row, now that we hold its lock
        if session.execute(text("SELECT 1 FROM claimable_shards WHERE id = :id"), {"id": shard.id}).first():
            return shard
    return None


def _close_claim(session: Session, runner_id: uuid.UUID, shard_id: uuid.UUID, outcome: str) -> None:
    if outcome not in CLAIM_OUTCOMES:
        raise ValueError(f"unknown claim outcome {outcome!r}; expected one of {CLAIM_OUTCOMES}")
    session.execute(
        update(RunnerClaim)
        .where(RunnerClaim.shard_id == shard_id, RunnerClaim.runner_id == runner_id, RunnerClaim.released_at.is_(None))
        .values(released_at=_now(), outcome=outcome)
    )


def finish_claim(session: Session, runner_id: uuid.UUID, shard_id: uuid.UUID) -> None:
    """The runner drove the shard to a terminal status: close its claim as `finished`. The shard
    keeps `runner_id`, so it still says which runner finished it.

    Example:
        >>> finish_claim(session, runner.id, shard.id)
    """
    _close_claim(session, runner_id, shard_id, "finished")
    session.flush()


def release_shard(session: Session, runner_id: uuid.UUID, shard_id: uuid.UUID) -> None:
    """Give the shard back unfinished (`runners stop --now`, SIGTERM, max lifetime): close the
    claim as `released` and clear its owner, so another runner can claim it and resume from its
    cursor. Its leases stay with it while its model still runs (a runner on this host takes them
    over); a runner that tore the model down releases them itself.

    Example:
        >>> release_shard(session, runner.id, shard.id)
    """
    _close_claim(session, runner_id, shard_id, "released")
    session.execute(
        update(RunShard).where(RunShard.id == shard_id, RunShard.runner_id == runner_id)
        .values(runner_id=None)
    )
    session.flush()


def month_spend_usd(session: Session, now: datetime | None = None) -> float:
    """This month's estimated spend: for every priced host (`usd_per_hour`), the hours it was up this
    month × its price. A host is up from `started_at` to `terminated_at`, or to `last_seen_at` while it was
    never terminated (a silent host stopped costing as far as we can tell; AWS Budgets is the real bill).

    Example:
        >>> month_spend_usd(session)      # one spot host of $0.35/h that ran 2 hours
        0.7
    """
    now = now or db_now(session)
    start = now.astimezone(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = 0.0
    for host in session.scalars(select(ComputeHost).where(ComputeHost.usd_per_hour.is_not(None))):
        end = min(host.terminated_at or host.last_seen_at, now)
        hours = (end - max(host.started_at, start)).total_seconds() / 3600
        total += max(hours, 0.0) * host.usd_per_hour
    return round(total, 4)
