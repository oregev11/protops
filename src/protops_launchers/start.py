"""`protops runner start --run RUN-n`: launch a runner for a run and wait until it is alive."""

import os
import time
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from protops_config.config import protops_user
from protops_db.models import Runner
from protops_launchers.api import mint_runner_token
from protops_launchers.base import LauncherError, get_launcher

# What a launched runner gets from this shell besides the API's address and its run token: its own knobs. No database
# and no storage setting, ever (K8).
API_PASSED_ENV = ("RUNNER_GPUS", "RUNNER_GPU_TYPE", "RUNNER_HOST", "RUNNER_DRAIN_TIMEOUT_S")
WAIT_S = 60.0


def start_runner(
    session_factory: Callable[[], Session], run_hid: str, runner_args: list[str], *, launcher: str = "local",
    ssh: str | None = None, env: dict = os.environ, wait_s: float = WAIT_S, sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic, token_for: Callable[[dict, str], str] = mint_runner_token,
) -> tuple[str, str, str]:
    """Start a runner for `run_hid` with `launcher`, then wait for it to register (for `--n-parallel`,
    the parent; `ssh` is the `user@host` target of the `ssh` launcher). Returns `(RNR-n, launcher name, launch ref)`. If it exits first (a wrong GPU, no
    free GPU …) or doesn't show up within `wait_s`, raises `LauncherError` with its last lines.

    Example:
        >>> start_runner(session_factory, "RUN-7", ["--run", "RUN-7"])
        ('RNR-5', 'local', 'protops-runner-RUN-7-3f2a9c')
    """
    chosen = get_launcher(launcher, target=ssh)
    if not env.get("PROTOPS_API_URL"):
        raise LauncherError("a runner works for the API: set PROTOPS_API_URL (and PROTOPS_API_KEY) where you start it")
    passed = {key: env[key] for key in API_PASSED_ENV if env.get(key)}   # + the API's address and a token for this run
    passed.update(PROTOPS_API_URL=env["PROTOPS_API_URL"], PROTOPS_API_TOKEN=token_for(env, run_hid))
    launch_ref = chosen.start(run_hid, runner_args, {**passed, "PROTOPS_USER": env.get("PROTOPS_USER") or protops_user()})
    deadline = clock() + wait_s
    while clock() < deadline:
        with session_factory() as session:   # the first to register is the parent of --n-parallel children
            hid = session.scalar(select(Runner.hid).where(Runner.launch_ref == launch_ref).order_by(Runner.handle))
        if hid is not None:
            return hid, chosen.name, launch_ref
        if not chosen.alive(launch_ref):
            raise LauncherError(f"runner {launch_ref} exited before registering; its last lines:\n{_last(chosen, launch_ref)}")
        sleep(1.0)
    raise LauncherError(f"runner {launch_ref} didn't register within {wait_s:.0f}s; its last lines:\n"
                        f"{_last(chosen, launch_ref)}")


def _last(launcher, launch_ref: str) -> str:
    return "\n".join(f"  {line}" for line in launcher.logs(launch_ref)[-15:]) or "  (no output)"
