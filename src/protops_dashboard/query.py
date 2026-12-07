"""What the dashboard shows, read in one go: `snapshot(session)` → plain JSON-able dicts.

Everything is derived on read from the workload tables (shards, hosts, leases, runners), with liveness on the DB's clock, so the page
shows the same truth `protops runners list` and `run status` do.

    snapshot(session)["attention"]
    [{'run': 'RUN-11', 'shard': 'SHD-30', 'kind': 'waiting', 'message': 'queued: no runner serves it',
      'command': 'protops runner start --run RUN-11'}]
"""

import os
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, selectinload

from protops_db.models import TERMINAL_RUN_STATUSES, ComputeHost, ComputeLease, Run, RunShard, Runner
from protops_db.workloads import db_now, month_spend_usd, runner_state

RECENT_FINISHED = 10   # finished runs shown below the unfinished ones


def _age(now: datetime, then: datetime | None) -> float | None:
    return None if then is None else round((now - then).total_seconds(), 1)


def _gpus(shard: RunShard) -> str:
    return f"GPU {','.join(lease.device for lease in shard.leases)}" if shard.leases else "cpu"


def snapshot(session: Session, monthly_budget_usd: float | None = None) -> dict:
    """The whole page's data: attention, hosts (with what holds each GPU), runners, runs, and this month's
    estimated cloud spend (`monthly_budget_usd`, the API's cap, when it has one).

    Example:
        >>> [r["hid"] for r in snapshot(session)["runners"] if r["state"] == "alive"]
        ['RNR-5']
    """
    now = db_now(session)
    runners = list(session.scalars(select(Runner).options(selectinload(Runner.host), selectinload(Runner.run))
                                   .order_by(Runner.handle.desc())))
    states = {r.id: runner_state(r, now) for r in runners}
    shards = list(session.scalars(
        select(RunShard).options(selectinload(RunShard.run), selectinload(RunShard.runner),
                                 selectinload(RunShard.leases).selectinload(ComputeLease.host))
        .where(RunShard.status.not_in(TERMINAL_RUN_STATUSES)).order_by(RunShard.handle)
    ))
    by_runner: dict = {}
    for shard in shards:
        by_runner.setdefault(shard.runner_id, []).append(shard)
    parents = {r.parent_id for r in runners if r.parent_id}
    return {
        "now": now.isoformat(),
        "attention": _attention(shards, states, runners, now),
        "hosts": _hosts(session, now, shards, runners, states),
        "runners": [_runner(r, states[r.id], now, by_runner.get(r.id, []), parents) for r in runners],
        "runs": _runs(session, shards),
        "spend": _spend(session, now, monthly_budget_usd),
    }


def _spend(session: Session, now: datetime, budget_usd: float | None) -> dict:
    """This month's estimated cloud spend (host-hours × $/h of rented hosts) and how many rented hosts are up now.

    Example:
        >>> _spend(session, now, 50.0)
        {'month_usd': 1.4, 'budget_usd': 50.0, 'cloud_hosts': 2}
    """
    live = session.scalar(select(func.count()).select_from(ComputeHost).where(
        ComputeHost.usd_per_hour.is_not(None), ComputeHost.status != "terminated"))
    return {"month_usd": round(month_spend_usd(session, now), 2), "budget_usd": budget_usd, "cloud_hosts": live}


def _attention(shards: list[RunShard], states: dict, runners: list[Runner], now: datetime) -> list[dict]:
    """What needs a human: interrupted shards (their runner went silent), queued runs that no
    live runner serves, and failed models held for inspection. Each with the command for it."""
    served = {r.run_id for r in runners if states[r.id] in ("alive", "draining")}
    out = []
    for shard in shards:
        run = shard.run
        if shard.runner is not None and states.get(shard.runner_id) == "dead":
            silent = f"{shard.runner.hid} went silent (laptop asleep? crashed?): shard {shard.shard_index} "
            if run.id in served:   # a live runner of the run takes it over by itself
                out.append({"run": run.hid, "shard": shard.hid, "kind": "interrupted", "command": None,
                            "message": silent + "will be taken over by a live runner of the run"})
            else:
                out.append({"run": run.hid, "shard": shard.hid, "kind": "interrupted",
                            "message": silent + "waits for a runner to resume it from its cursor",
                            "command": f"protops runner start --run {run.hid} --shard {shard.shard_index}"})
        elif shard.runner is None and run.id not in served and run.spot_wait_until and run.spot_wait_until > now:
            out.append({"run": run.hid, "shard": shard.hid, "kind": "waiting",   # started, SkyPilot is retrying for capacity
                        "message": f"{shard.status}: waiting for spot capacity until {run.spot_wait_until.astimezone():%H:%M} "
                                   "(no GPU is rented while it waits)",
                        "command": f"protops run cancel {run.hid}   (gives up)"})
        elif shard.runner is None and run.id not in served:
            out.append({"run": run.hid, "shard": shard.hid, "kind": "waiting",
                        "message": f"{shard.status}: no runner serves it",
                        "command": f"protops runner start --run {run.hid}"
                                   + (f" --n-parallel {run.n_shards}" if run.n_shards > 1 else "")})
    for runner in runners:   # a failed shard's model kept for inspection (--hold-on-failure)
        if states[runner.id] == "holding" and runner.run is not None:
            out.append({"run": runner.run.hid, "shard": None, "kind": "holding",
                        "message": f"{runner.hid} keeps a failed shard's model (and its GPU) until "
                                   f"{runner.holding_until.astimezone():%H:%M} for inspection",
                        "command": f"protops run shell {runner.run.hid}   (end it: protops run cancel {runner.run.hid})"})
    return out


def _hosts(session: Session, now: datetime, shards: list[RunShard], runners: list[Runner], states: dict) -> list[dict]:
    """Live hosts: each GPU free or held (by which runner, for which shard), and the CPU runners there."""
    open_leases = {(lease.host_id, lease.device): lease for lease in session.scalars(
        select(ComputeLease).where(ComputeLease.released_at.is_(None)))}
    shard_of = {s.id: s for s in shards}
    hosts = session.scalars(select(ComputeHost).where(ComputeHost.status != "terminated").order_by(ComputeHost.handle))
    out = []
    for host in hosts:
        devices = []
        for device in host.devices:
            lease = open_leases.get((host.id, device))
            shard = shard_of.get(lease.shard_id) if lease else None
            devices.append({
                "device": f"GPU {device}", "runner": shard.runner.hid if shard and shard.runner else None,
                "shard": shard.hid if shard else None, "run": shard.run.hid if shard else None,
                "progress": _progress(shard) if shard else None, "held": lease is not None,
            })
        holders = {lease.runner_id for lease in open_leases.values()}
        cpu = [f"{r.hid} {r.run.hid if r.run else ''}".strip() for r in runners
               if r.host_id == host.id and states[r.id] in ("alive", "draining", "holding") and r.id not in holders]
        out.append({"hid": host.hid, "name": host.name, "gpu_type": host.gpu_type, "status": host.status,
                    "instance_type": host.instance_type, "spot": host.spot, "usd_per_hour": host.usd_per_hour,
                    "last_seen_s": _age(now, host.last_seen_at), "devices": devices, "cpu_runners": cpu})
    return out


def _runner(runner: Runner, state: str, now: datetime, shards: list[RunShard], parents: set) -> dict:
    return {
        "hid": runner.hid, "host": runner.host.name, "run": runner.run.hid if runner.run else None,
        "role": "child" if runner.parent_id else ("parent" if runner.id in parents else None),
        "started_by": runner.started_by, "state": state, "exit_reason": runner.exit_reason,
        "heartbeat_s": _age(now, runner.heartbeat_at), "launcher": runner.launcher, "last_error": runner.last_error,
        "working_on": [f"{s.run.hid}/{s.hid} ({_gpus(s)})" for s in shards],
    }


def _progress(shard: RunShard) -> int | None:
    if not shard.total_expected:
        return None
    return min(100, round(100 * shard.processed_count / shard.total_expected))


def _runs(session: Session, shards: list[RunShard]) -> list[dict]:
    unfinished = {s.run_id for s in shards}
    finished = session.scalars(select(Run.id).where(Run.status.in_(TERMINAL_RUN_STATUSES), Run.cleared_at.is_(None))
                               .order_by(Run.finished_at.desc().nulls_last()).limit(RECENT_FINISHED))
    ids = list(unfinished) + list(finished)
    runs = session.scalars(select(Run).options(selectinload(Run.shards).selectinload(RunShard.runner),
                                               selectinload(Run.shards).selectinload(RunShard.leases))
                           .where(Run.id.in_(ids)).order_by(Run.handle.desc()))
    return [{
        "hid": run.hid, "gpu": run.gpu, "n_shards": run.n_shards, "status": run.status,
        "model": f"{run.model_name} {run.model_version}", "task": run.task, "submitted_by": run.submitted_by,
        "produced": run.produced_count, "processed": run.processed_count, "total": run.total_expected,
        "error": run.error_summary, "started_at": run.started_at.isoformat() if run.started_at else None,
        "shards": [{"hid": s.hid, "index": s.shard_index, "status": s.status,
                    "runner": s.runner.hid if s.runner else None,
                    "device": _gpus(s) if s.runner and s.status not in TERMINAL_RUN_STATUSES else None,
                    "progress": _progress(s)} for s in run.shards],
    } for run in runs]


def read_only_snapshot(session: Session) -> dict:
    """`snapshot()` in a transaction Postgres itself keeps read-only: the page can't write, whatever its queries do.
    Call it on a session that has not run anything yet (the setting must come first in the transaction).

    Example:
        >>> read_only_snapshot(session)["runners"][0]["hid"]
        'RNR-5'
    """
    session.execute(text("SET TRANSACTION READ ONLY"))
    budget = os.environ.get("PROTOPS_MONTHLY_BUDGET_USD")   # the API's own cap, shown next to the spend
    try:
        return snapshot(session, float(budget) if budget else None)
    finally:
        session.rollback()
