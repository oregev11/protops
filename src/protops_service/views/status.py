"""`protops run status` output.

Everything is derived from the RUN row on read, nothing is stored. The
timing math (elapsed, linear ETA) lives in `protops_db.run_timing`, shared
with the orchestrator's live report.
"""

from datetime import datetime

from protops_db.handles import format_handle
from protops_db.models import Run
from protops_db.models import TERMINAL_RUN_STATUSES, RunShard
from protops_db.run_timing import elapsed_seconds, eta_seconds, format_duration
from protops_db.workloads import runner_state
from protops_prep import outcome as prep_outcome


def format_status(run: Run, now: datetime) -> str:
    """The `protops run status` text for `run` as of `now`.

    Example:
        >>> print(format_status(run, now))
        run:     RUN-7  (5b0c…)
        status:  running
        model:   mock-model 0.2.0 (score) — 42,300 / 100,000 produced
        code:    60a2b96f…
        bleaching: keep_chains → drop_water → strip_gaps; 1 input skipped
        orchestrator: 41,800 / 42,300 written  (500 behind)
        gpu:     A10G · 2 shards · submitted by alice
        shard 0: SHD-7 running — RNR-5 (alive) on alice-laptop GPU 0
        shard 1: SHD-8 running — RNR-6 interrupted (no heartbeat for 2m 03s) — resume: protops runner start --run RUN-7 --shard 1
        elapsed: 6m 12s
        eta:     8m 27s remaining
    """
    produced = f"{run.produced_count:,}"
    target = f" / {run.total_expected:,}" if run.total_expected is not None else ""
    behind = run.produced_count - run.processed_count
    prep = prep_outcome.merge(run.prep, [shard.prep for shard in run.shards])  # recipe + every shard's skips
    lines = [
        f"run:     {format_handle(run)}  ({run.id})",
        f"status:  {run.status}",
        f"model:   {run.model_name} {run.model_version} ({run.task}) — {produced}{target} produced",
        f"code:    {run.git_sha or 'unknown'}",
        *([f"pinned:  {run.model_image}"] if run.model_image_pinned and run.model_image else []),
        *([f"image:   built from {run.build_record['git_sha'][:12]}{' (uncommitted changes)' if run.build_record.get('dirty') else ''}"]
          if run.build_record else []),
        *([f"source:  {run.build_record['source']}"] if run.build_record and run.build_record.get("source") else []),
        *([f"bleaching: {prep_outcome.summary(prep)}"] if prep else []),
        f"orchestrator: {run.processed_count:,} / {produced} written  ({behind:,} behind)",
    ]
    if run.shards:  # runs from before shards existed have none
        shards = f"{run.n_shards} shard{'s' if run.n_shards != 1 else ''}"
        lines.append(f"gpu:     {run.gpu or 'none (cpu)'} · {shards} · submitted by {run.submitted_by or 'unknown'}")
        lines += [f"shard {shard.shard_index}: {shard.hid} {shard.status} — {shard_owner(shard, run, now)}"
                  for shard in run.shards]
    if waiting := spot_wait_line(run, now):
        lines.append(waiting)
    elapsed = elapsed_seconds(run, now)
    lines.append(f"elapsed: {format_duration(elapsed)}" if elapsed is not None else "elapsed: not started")
    eta = eta_seconds(run, now)
    if eta is not None:
        lines.append(f"eta:     {format_duration(eta)} remaining")
    if run.error_summary:
        lines.append(f"error:   {run.error_summary}")
    if run.report_uri:
        lines.append(f"report:  {run.report_uri}")
    return "\n".join(lines)


def where_it_runs(shard: RunShard) -> str:
    """` on <host> GPU 0,1` for a shard holding GPUs, ` on <host>` for a CPU one, else ``.

    Example:
        >>> where_it_runs(shard)
        ' on alice-laptop GPU 0'
    """
    if shard.leases:
        return f" on {shard.leases[0].host.name} GPU {','.join(lease.device for lease in shard.leases)}"
    if shard.runner is not None and shard.runner.host is not None:
        return f" on {shard.runner.host.name}"
    return ""


def spot_wait_line(run: Run, now: datetime) -> str | None:
    """`spot:` line of a start that waits for spot capacity (`--spot-wait`); None when nothing is waiting."""
    if run.spot_wait_until is None or run.spot_wait_until <= now:
        return None
    return (f"spot:    waiting for spot capacity until {run.spot_wait_until.astimezone():%H:%M} (no GPU is rented while it waits; "
            f"SkyPilot's controller VM, ~$0.08/h, is); {run.hid} starts by itself when it comes, "
            f"`protops run cancel {run.hid}` gives up")


def shard_owner(shard: RunShard, run: Run, now: datetime) -> str:
    """Who is working on a shard, or why nobody is: its runner and that runner's
    state; "interrupted" when the runner went silent (a laptop asleep, a crash), with the command
    that resumes it; or "waiting for a runner". "Interrupted" is derived, never stored.

    Example:
        >>> shard_owner(shard, run, now)
        'RNR-5 interrupted (no heartbeat for 2h 03m 00s) — resume: protops runner start --run RUN-7 --shard 0'
    """
    runner = shard.runner
    resume = f"protops runner start --run {run.hid} --shard {shard.shard_index}"
    if shard.status in TERMINAL_RUN_STATUSES:
        if shard.status == "failed" and runner is not None and runner_state(runner, now) == "holding":
            return (f"model held by {runner.hid} until {runner.holding_until.astimezone():%H:%M} for inspection — "
                    f"protops run shell {run.hid} --shard {shard.shard_index} (protops run cancel {run.hid} ends it)")
        return f"done by {runner.hid}" if runner else "done"
    if runner is None:
        return f"waiting for a runner — start it: {resume}"
    state = runner_state(runner, now)
    if state == "dead":
        silent = format_duration((now - runner.heartbeat_at).total_seconds())
        return f"{runner.hid} interrupted (no heartbeat for {silent}) — resume: {resume}"
    if state == "stopped":
        return f"{runner.hid} stopped — resume: {resume}"
    return f"{runner.hid} ({state}){where_it_runs(shard)}"
