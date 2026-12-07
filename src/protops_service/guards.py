"""Cost guards: a launcher that rents machines never surprises anyone.

Applied by the API's `start_runner` to a launcher with `rents_machines = True` (`skypilot`, and the test `fakecloud`):
the only path that spends. The caps are `LaunchConfig` settings (API env), not a table:

    PROTOPS_MAX_NODES=4  PROTOPS_MONTHLY_BUDGET_USD=50  PROTOPS_MAX_LIFETIME=6h
    POST /runs/RUN-9/start {runner_args: [--run RUN-9 --n-parallel 8]}
      → 409: --n-parallel 8 asks for 8 VMs; PROTOPS_MAX_NODES allows 4

1. **Max VMs per launch**: `--n-parallel` ≤ `PROTOPS_MAX_NODES` (default 4).
2. **Monthly budget**: this month's estimated spend (host-hours × $/h from `compute_hosts`) must be under
   `PROTOPS_MONTHLY_BUDGET_USD`; over it, no launch. Unset = no check.
3. **Hard max lifetime per VM** (a `--hold-on-failure` is cut to it: `cap_hold`): `--max-lifetime` (default `PROTOPS_MAX_LIFETIME`, 6h) goes to every runner, which hands
   its shard back and exits `max_lifetime`; the launcher's own autodown backs it.
4. **Starts in flight**: a start holds an API thread until the launcher returns (minutes on a cloud), so more than
   `PROTOPS_MAX_CONCURRENT_STARTS` (default 3) at once get 429 + `Retry-After`, and the CLI waits its turn.
5. AWS Budgets (Terraform) is the outside safety net.
"""

import threading
from contextlib import contextmanager

from sqlalchemy.orm import Session

from protops_config.config import LaunchConfig
from protops_core.durations import parse_duration
from protops_db.workloads import month_spend_usd
from protops_launchers.base import split_n_parallel
from protops_wire.errors import Conflict, TooBusy


def check_launch(session: Session, launch: LaunchConfig, runner_args: list[str]) -> None:
    """Refuse (`Conflict`, HTTP 409) a start that breaks a guard.

    Example:
        >>> check_launch(session, LaunchConfig(max_nodes=4), ["--run", "RUN-9", "--n-parallel", "8"])
        Conflict: --n-parallel 8 asks for 8 VMs; PROTOPS_MAX_NODES allows 4 …
    """
    nodes, _ = split_n_parallel(runner_args)
    if nodes > launch.max_nodes:
        raise Conflict(f"--n-parallel {nodes} asks for {nodes} VMs; PROTOPS_MAX_NODES allows {launch.max_nodes} "
                       "(raise it on the API on purpose, or start fewer)")
    if launch.monthly_budget_usd is None:
        return
    spent = month_spend_usd(session)
    if spent >= launch.monthly_budget_usd:
        raise Conflict(f"this month's estimated spend ${spent:.2f} is over the ${launch.monthly_budget_usd:.2f} budget "
                       f"(PROTOPS_MONTHLY_BUDGET_USD) by ${spent - launch.monthly_budget_usd:.2f}: no new VMs")


def with_max_lifetime(runner_args: list[str], launch: LaunchConfig) -> list[str]:
    """`runner_args` with `--max-lifetime` (the flag you gave, else the default): every rented machine ends.

    Example:
        >>> with_max_lifetime(["--run", "RUN-9"], LaunchConfig(max_lifetime="2h"))
        ['--run', 'RUN-9', '--max-lifetime', '7200s']
    """
    if any(arg == "--max-lifetime" or arg.startswith("--max-lifetime=") for arg in runner_args):
        return runner_args
    return [*runner_args, "--max-lifetime", f"{int(parse_duration(launch.max_lifetime))}s"]


def cap_hold(runner_args: list[str], launch: LaunchConfig) -> tuple[list[str], list[str]]:
    """`--hold-on-failure` on a rented machine keeps a paid VM alive, so it can't outlast the VM's lifetime (and
    the lifetime is what the budget counts on): a longer hold is cut to `--max-lifetime`; returns the args and the notices.

    Example:
        >>> cap_hold(["--hold-on-failure", "10h"], LaunchConfig(max_lifetime="2h"))
        (['--hold-on-failure', '7200s'], ['--hold-on-failure 10h is longer than the 2h max lifetime: cut to 2h'])
    """
    lifetime = _flag_seconds(runner_args, "--max-lifetime") or int(parse_duration(launch.max_lifetime))
    held = _flag_seconds(runner_args, "--hold-on-failure")
    if held is None or held <= lifetime:
        return runner_args, []
    args = list(runner_args)
    if "--hold-on-failure" in args:
        args[args.index("--hold-on-failure") + 1] = f"{lifetime}s"
    else:   # --hold-on-failure=DUR
        args = [f"--hold-on-failure={lifetime}s" if arg.startswith("--hold-on-failure=") else arg for arg in args]
    return args, [f"--hold-on-failure {_pretty(held)} is longer than the {_pretty(lifetime)} max lifetime: cut to {_pretty(lifetime)}"]


def _flag_seconds(args: list[str], flag: str) -> int | None:
    for i, arg in enumerate(args):
        if arg == flag and i + 1 < len(args):
            return int(parse_duration(args[i + 1]))
        if arg.startswith(flag + "="):
            return int(parse_duration(arg.split("=", 1)[1]))
    return None


def _pretty(seconds: int) -> str:
    return f"{seconds // 3600}h" if seconds % 3600 == 0 else f"{seconds // 60}m" if seconds % 60 == 0 else f"{seconds}s"


class StartSlots:
    """Counts the starts in flight in this process (the API is one uvicorn process); a start over the limit is refused, not queued,
    because a waiting request would hold the very thread this guard protects.

    Example:
        >>> slots = StartSlots()
        >>> with slots.take(limit=1):
        ...     slots.take(limit=1).__enter__()
        TooBusy: 1 runner start(s) already in progress (PROTOPS_MAX_CONCURRENT_STARTS=1) …
    """

    def __init__(self) -> None:
        self._lock, self._busy = threading.Lock(), 0

    @contextmanager
    def take(self, limit: int, retry_after_s: int = 30):
        with self._lock:
            if self._busy >= limit:
                raise TooBusy(f"{self._busy} runner start(s) already in progress (PROTOPS_MAX_CONCURRENT_STARTS={limit}): "
                              f"try again in {retry_after_s}s", retry_after_s)
            self._busy += 1
        try:
            yield
        finally:
            with self._lock:
                self._busy -= 1


STARTS = StartSlots()
