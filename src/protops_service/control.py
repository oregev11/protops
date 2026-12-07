"""What `protops run cancel`, `runners stop` and `run shell` need from the server.

    cancel_text        cancel a run (or end the hold of a failed one); the line the CLI prints
    stop_runner_text   drain a runner, and with `now` have its launcher stop it; the line the CLI prints
    shell_target       which container, on which host, `run shell` should open (the CLI opens it itself)

The words are the ones the commands print from the database, so both paths say the same thing.
"""

from collections.abc import Callable

from sqlalchemy.orm import Session

from protops_db.handles import HandleError, format_handle, get_by_handle
from protops_db.models import Run
from protops_db.workloads import cancel_run, end_holds, stop_runner
from protops_launchers.base import LauncherError, get_launcher, launcher_names
from protops_launchers.shell import resolve_shell_target
from protops_wire.dto import ShellTargetReply
from protops_wire.errors import Conflict, NotFound


def cancel_text(session: Session, run: Run, stop_launches: Callable[[], str] | None = None) -> str:
    """Cancel the run and commit. A run that is over but still holds a failed model (`--hold-on-failure`) gets its hold
    ended instead; a run that is over and holds nothing is a `Conflict`."""
    try:
        cancelled = cancel_run(session, run.id)
    except ValueError as exc:
        holding = end_holds(session, run.id)
        if not holding:
            raise Conflict(str(exc)) from None
        session.commit()
        return f"{exc}; ended the hold of {', '.join(r.hid for r in holding)}: its model is stopped at its next look"
    session.commit()
    stopped = stop_launches() if stop_launches else ""   # machines a launcher rented for it (SkyPilot), even if no runner registered
    if cancelled.status == "cancelled":
        return f"cancelled {format_handle(cancelled)} — it had not started{stopped}"
    return f"cancelling {format_handle(cancelled)} — the orchestrator stops at its next poll{stopped}"


def stop_runner_text(session: Session, handle: str, now: bool, launcher_for: Callable = get_launcher) -> str:
    """Drain the runner (`now`: also hand its shards back and stop its container) and commit."""
    try:
        runner = get_by_handle(session, handle, expected="RNR")
    except HandleError as exc:
        raise NotFound(str(exc)) from None
    handed_back = stop_runner(session, runner.id, now=now)
    session.commit()
    if not now:
        return f"{runner.hid} draining: it finishes what it holds, claims nothing new, then exits"
    stopped = bool(runner.launch_ref and runner.launcher in launcher_names() and launcher_for(runner.launcher).stop(runner.launch_ref))
    shards = ", ".join(s.hid for s in handed_back) or "nothing"
    how = "stopped" if stopped else f"not stopped here (no container {runner.launch_ref or 'to stop'} on this machine)"
    return f"{runner.hid} {how}; handed back {shards}: it writes nothing more, another runner resumes from the cursor"


def shell_target(session: Session, run: Run, runner: bool, shard: int | None, this_host: str | None) -> ShellTargetReply:
    """Where the run's live shard (its model, or its runner) is; `this_host` is the name of the machine asking."""
    try:
        target = resolve_shell_target(session, run, runner=runner, this_host=this_host, shard_index=shard)
    except LauncherError as exc:
        raise Conflict(str(exc)) from None
    return ShellTargetReply(shard=target.shard, host=target.host, launcher=target.launcher, container=target.container,
                            where=target.where)
