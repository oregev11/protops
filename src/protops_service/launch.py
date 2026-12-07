"""The API starts runners: where a runner runs is a setting of the API
deployment (`LaunchConfig`), not a flag the CLI passes.

    start_runner(...)   mint a token for the run, build the runner's flags, hand them to the configured launcher
    launch_status(...)  is it alive, did it register, what did it say

The token is made here and handed to the launcher as `PROTOPS_API_TOKEN` next to the address a runner reaches the API
at (`PROTOPS_RUNNER_API_URL`); the machine gets nothing else (K8). The flags are checked with the runner's own parser
and must name this run, so a request cannot make a runner serve another one.
"""

import argparse
import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from protops_compute.image_registry import ImageRegistry
from protops_config.config import ApiAuthConfig, LaunchConfig
from protops_db.models import Run
from protops_db.models import Runner as RunnerRow
from protops_core.durations import parse_duration
from protops_launchers import LauncherError, get_launcher
from protops_launchers.spotprice import PriceUnavailable, format_preview, get_spot_prices
from protops_runner.runner import add_arguments
from protops_service.pinning import ensure_model_image
from protops_service.guards import STARTS, StartSlots, cap_hold, check_launch, with_max_lifetime
from protops_service.tokens import TokenError, mint
from protops_wire.dto import LaunchRunner, LaunchStatus, StartRunReply
from protops_wire.errors import Conflict, ServerNotConfigured

log = logging.getLogger(__name__)


class LaunchSetupError(ServerNotConfigured):
    """The API is not set up to start runners (a missing setting), or the launcher failed; the message says which."""


def check_runner_args(run: Run, runner_args: list[str]) -> None:
    """The flags are the runner's own, and `--run` names this run (a handle or its uuid)."""
    parser = argparse.ArgumentParser(prog="runner", exit_on_error=False)
    add_arguments(parser)
    try:
        parsed = parser.parse_args(runner_args)
    except (argparse.ArgumentError, SystemExit) as exc:
        raise Conflict(f"not the runner's flags: {runner_args} ({exc})") from None
    if parsed.run not in (run.hid, str(run.id)):
        raise Conflict(f"--run {parsed.run} is not {run.hid}: a runner started for one run serves that run")


def split_spot_wait(runner_args: list[str]) -> tuple[list[str], float | None]:
    """The flags without `--spot-wait`, and its seconds (None when absent). It is the API's to enforce, not the runner's.

    Example:
        >>> split_spot_wait(["--run", "RUN-9", "--spot", "--spot-wait", "12h"])
        (['--run', 'RUN-9', '--spot'], 43200.0)
    """
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--spot-wait")
    try:
        found, rest = parser.parse_known_args(runner_args)
        return rest, (float(parse_duration(found.spot_wait)) if found.spot_wait else None)
    except (argparse.ArgumentError, ValueError) as exc:
        raise Conflict(f"--spot-wait: {exc}") from None


def start_runner(session: Session, run: Run, runner_args: list[str], started_by: str | None, auth: ApiAuthConfig,
                 launch: LaunchConfig, launcher_for: Callable = get_launcher,
                 registry: ImageRegistry | None = None, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 slots: StartSlots = STARTS) -> StartRunReply:
    """Start one runner for `run` with the configured launcher; returns how to find it again. First the run's model
    image must be where that runner will pull it from (`ensure_model_image`: an error otherwise, before anything is
    rented), and it is pinned to the exact image if it was not yet.

    `--spot --spot-wait 12h`: SkyPilot keeps retrying for spot capacity (renting nothing meanwhile); this call
    records the deadline on the run and hands the runner `--start-by`, so neither a closed terminal nor late capacity
    can leave a start running for ever. `cancel_overdue_spot_wait` enforces it."""
    check_runner_args(run, runner_args)
    runner_args, spot_wait_s = split_spot_wait(runner_args)
    if run.status in ("succeeded", "cancelled"):   # a failed run stays restartable (`--shard I` re-runs its failed shard)
        raise Conflict(f"{run.hid} is already {run.status}, so there is nothing to run. "
                       f"`protops run reproduce {run.hid}` makes the same run again")
    if not launch.runner_api_url:
        raise LaunchSetupError("the API doesn't know its own address as a runner sees it: set PROTOPS_RUNNER_API_URL "
                               "(e.g. http://host.docker.internal:8000) on the API")
    try:
        launcher = launcher_for(launch.launcher, target=launch.ssh_target, gpu=run.gpu)
        rents = getattr(launcher, "rents_machines", False)
        if spot_wait_s is not None and not (rents and "--spot" in runner_args):
            raise Conflict("--spot-wait needs --spot and a launcher that rents machines (the API's is "
                           f"{launch.launcher!r}): it is how long a spot start may wait for capacity")
        ensure_model_image(session, run, registry, rents)
        if rents:   # the only path that spends
            check_launch(session, launch, runner_args)
            runner_args, notices = cap_hold(with_max_lifetime(runner_args, launch), launch)   # a held failed model can't outlast its VM
            for notice in notices:
                log.warning(notice)
        if spot_wait_s is not None:
            deadline = now() + timedelta(seconds=spot_wait_s)
            runner_args = [*runner_args, "--start-by", deadline.isoformat()]
        token = mint(run.id, auth)
        env = {"PROTOPS_API_URL": launch.runner_api_url, "PROTOPS_API_TOKEN": token,
               "PROTOPS_USER": started_by or "api", **dict(launch.machine)}
        if rents:   # a start holds this thread for minutes: only so many at once
            with slots.take(launch.max_concurrent_starts):
                launch_ref = launcher.start(run.hid, runner_args, env)
        else:
            launch_ref = launcher.start(run.hid, runner_args, env)
        if spot_wait_s is not None or run.spot_wait_until is not None:   # a new start replaces an older start's deadline
            run.spot_wait_until = deadline if spot_wait_s is not None else None
            session.commit()
        timeout = getattr(launcher, "start_timeout_s", None)
        return StartRunReply(launch_ref=launch_ref, launcher=launcher.name,
                             start_timeout_s=max(timeout or 0, spot_wait_s or 0) or None)
    except TokenError as exc:
        raise LaunchSetupError(str(exc)) from None
    except LauncherError as exc:
        raise LaunchSetupError(str(exc)) from None


def stop_launch(run: Run, launch_ref: str, launch: LaunchConfig, launcher_for: Callable = get_launcher) -> bool:
    """Stop what `start_runner` started (a start that never registered must not keep rented machines billing)."""
    try:
        return launcher_for(launch.launcher, target=launch.ssh_target, gpu=run.gpu).stop(launch_ref)
    except LauncherError as exc:
        raise LaunchSetupError(str(exc)) from None


def _stop_run_jobs(run: Run, launch: LaunchConfig, launcher_for: Callable) -> int:
    """Stop every job of the run in the launcher that rents machines; how many (0 for `local`, `ssh`). Raises `LauncherError`."""
    launcher = launcher_for(launch.launcher, target=launch.ssh_target, gpu=run.gpu)
    stopper = getattr(launcher, "stop_run", None)
    return stopper(run.hid) if stopper else 0


def stop_run_launches(run: Run, launch: LaunchConfig, launcher_for: Callable = get_launcher) -> str:
    """What `run cancel` adds for a launcher that rents machines: stop every job of the run, found by name, so a start that
    never registered cannot go on billing. Returns a sentence for the CLI ('' when there is nothing to say)."""
    try:
        stopped = _stop_run_jobs(run, launch, launcher_for)
    except LauncherError as exc:
        return f"; could NOT check for rented machines ({exc}): look with the launcher's own tools"
    if not stopped:
        return ""
    # A cancel asks SkyPilot to tear the job's VM down; it is not proof the VM is gone (one stayed up for 10+ minutes).
    return (f"; stopped {stopped} rented job(s). A machine that was already launched can take minutes to go: "
            "check with `aws ec2 describe-instances` (tag skypilot-cluster-name) before you walk away")


def cancel_overdue_spot_wait(session: Session, run: Run, launch: LaunchConfig, launcher_for: Callable = get_launcher,
                             now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> str:
    """A `--spot-wait` that ran out with no runner registered: cancel the run's SkyPilot jobs, so SkyPilot's jobs
    controller VM stops billing too, and forget the wait. Called whenever a request touches the run (there is no scheduler
    of our own, v1); returns a sentence for the caller ('' when nothing was overdue). A registered runner clears the wait,
    so an overdue one means nothing came up."""
    if run.spot_wait_until is None or now() <= run.spot_wait_until:
        return ""
    deadline = run.spot_wait_until
    try:
        stopped = _stop_run_jobs(run, launch, launcher_for)
    except LauncherError as exc:   # keep the deadline: the next request that touches the run tries again
        log.warning("%s: could not cancel the overdue spot wait: %s", run.hid, exc)
        return (f"the spot wait of {run.hid} is overdue (deadline {deadline:%Y-%m-%d %H:%M %Z}) but could NOT be cancelled ({exc}): "
                "it will be tried again on the next request; `protops run cancel` also stops it")
    run.spot_wait_until = None   # only after the stop worked (or found nothing): the deadline is the guarantee
    session.commit()
    return f"no spot capacity by {deadline:%Y-%m-%d %H:%M %Z}: the wait was cancelled" + (f" ({stopped} job stopped)" if stopped else "")


def spot_price_text(run: Run, launch: LaunchConfig, max_lifetime: str | None, launcher_for: Callable = get_launcher,
                    spot_prices_for: Callable = get_spot_prices) -> str:
    """`runner start --run RUN-n --spot --dry-run`: what spot costs now for this run's GPU, and the spot quota. Rents nothing."""
    launcher = launcher_for(launch.launcher, target=launch.ssh_target, gpu=run.gpu)
    if not getattr(launcher, "rents_machines", False):
        raise Conflict(f"the API's launcher is {launch.launcher!r}: it rents nothing, so there is no spot price")
    try:
        accelerators, _ = launcher.accelerators()
        preview = spot_prices_for(launcher.infra).preview(accelerators)
        hours = float(parse_duration(max_lifetime or launch.max_lifetime)) / 3600
    except PriceUnavailable as exc:
        raise Conflict(str(exc)) from None
    except ValueError as exc:
        raise Conflict(f"--max-lifetime: {exc}") from None
    return format_preview(preview, hours)


def launch_status(session: Session, run: Run, launch_ref: str, launch: LaunchConfig,
                  launcher_for: Callable = get_launcher) -> LaunchStatus:
    """Is the runner started with `launch_ref` alive, which runner rows carry it, and (until one registered) its last lines."""
    cancel_overdue_spot_wait(session, run, launch, launcher_for)
    launcher = launcher_for(launch.launcher, target=launch.ssh_target)
    rows = session.scalars(select(RunnerRow).where(RunnerRow.run_id == run.id, RunnerRow.launch_ref == launch_ref)
                           .order_by(RunnerRow.handle)).all()
    try:
        alive = launcher.alive(launch_ref)
        logs = [] if rows else launcher.logs(launch_ref)[-15:]
    except LauncherError as exc:
        raise LaunchSetupError(str(exc)) from None
    return LaunchStatus(alive=alive, runners=[LaunchRunner(hid=r.hid, status=r.status) for r in rows], logs=logs)
