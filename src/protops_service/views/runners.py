"""`protops runners list` output: one line per runner, with what
it works on right now. Derived on read, like `run status`."""

from datetime import datetime

from protops_db.models import Runner, RunShard
from protops_db.run_timing import format_duration
from protops_db.workloads import runner_state

# How each `runners.exit_reason` reads in the table: `stopped` is "someone ran `runners stop`".
EXIT_WORDS = {"stopped": "drained", "done": "done", "sigterm": "sigterm", "lost_claim": "lost claim",
              "crashed": "crashed", "max_lifetime": "max lifetime"}
COLUMNS = ("RNR", "HOST", "RUN", "ROLE", "BY", "STATE", "HEARTBEAT", "WORKING ON")


def working_on(shards: list[RunShard]) -> str:
    """`RUN-7/SHD-7 (GPU 0)`, `RUN-9/SHD-9 (cpu)`, or `-`."""
    def device(shard: RunShard) -> str:
        return f"GPU {','.join(lease.device for lease in shard.leases)}" if shard.leases else "cpu"
    return ", ".join(f"{s.run.hid}/{s.hid} ({device(s)})" for s in shards) or "-"


def role(runner: Runner, rows: list[tuple[Runner, list[RunShard]]]) -> str:
    """`child` of a `--n-parallel` parent, `parent` of children, else `-`."""
    if runner.parent_id is not None:
        return "child"
    return "parent" if any(other.parent_id == runner.id for other, _ in rows) else "-"


def format_runners(rows: list[tuple[Runner, list[RunShard]]], now: datetime) -> str:
    """The table, columns padded to fit.

    Example:
        >>> print(format_runners([(runner, shards)], now))
        RNR    HOST         RUN    ROLE    BY    STATE  HEARTBEAT  WORKING ON
        RNR-5  alice-laptop  RUN-7  parent  alice  alive  2s         -
        RNR-6  alice-laptop  RUN-7  child   alice  alive  1s         RUN-7/SHD-7 (GPU 0)
    """
    lines = [COLUMNS] + [(
        runner.hid, runner.host.name, runner.run.hid if runner.run else "-", role(runner, rows), runner.started_by or "-",
        runner_state(runner, now) + (f" ({EXIT_WORDS.get(runner.exit_reason, runner.exit_reason)})"
                                     if runner.exit_reason else ""),
        format_duration((now - runner.heartbeat_at).total_seconds()), working_on(shards),
    ) for runner, shards in rows]
    widths = [max(len(row[i]) for row in lines) for i in range(len(COLUMNS))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in lines)
