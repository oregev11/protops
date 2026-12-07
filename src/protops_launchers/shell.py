"""`protops run shell RUN-n`: which container to open a shell in, and where.

Users never need host names or container ids: they come from the DB.

    target = resolve_shell_target(session, run)                 # the model's container (its one live shard)
    target = resolve_shell_target(session, run, shard_index=1)  # shard 1's, when several are running
    target = resolve_shell_target(session, run, runner=True)    # its runner's container
    argv = get_launcher(target.launcher, target=target.where).shell_command(target.container)

On the lab box the shard's runner says where it is: launcher `ssh`, launch ref
`user@host:container`, so the shell goes `ssh -t user@host docker exec -it <container>`. A failed
shard whose runner is holding its model (`--hold-on-failure`) can still be opened.
"""

import os
import socket
from dataclasses import dataclass

from sqlalchemy.orm import Session

from protops_compute import container_name_for
from protops_db.models import TERMINAL_RUN_STATUSES, ComputeHost, Run
from protops_db.workloads import db_now
from protops_launchers.base import LauncherError


# A host row keeps the launcher of the first runner that registered it. `manual` (a `runner run`
# in a terminal) and `compose` runners are containers on this machine too: `local` opens them.
THIS_MACHINE = {"local", "manual", "compose"}


@dataclass(frozen=True)
class ShellTarget:
    """Where `run shell` goes: a container on a host, reached through that host's launcher."""

    shard: str
    host: str
    launcher: str
    container: str
    where: str | None = None   # what the launcher needs to find the machine: `user@host` (ssh), `job/rank` (skypilot)


def resolve_shell_target(session: Session, run: Run, runner: bool = False, this_host: str | None = None,
                         shard_index: int | None = None) -> ShellTarget:
    """The container of the run's live shard: its model (default) or its runner (`runner=True`).
    `shard_index` picks one when several are running; without it there must be exactly one.
    Raises `LauncherError` saying why there is nothing to open (finished, not started, several
    live shards and no `--shard`, a `--model-endpoint` model, a runner without a container,
    another machine).

    Example:
        >>> resolve_shell_target(session, run).container
        'protops-model-RUN-7-SHD-1'
    """
    now = db_now(session)
    held = [s for s in run.shards if s.status == "failed" and s.runner is not None
            and s.runner.holding_until is not None and s.runner.holding_until > now]
    if run.status in TERMINAL_RUN_STATUSES and not held:
        raise LauncherError(f"{run.hid} is {run.status}: its containers are gone (its output: protops run logs {run.hid})")
    live = [s for s in run.shards if s.status not in TERMINAL_RUN_STATUSES and s.runner is not None] + held
    if shard_index is not None:
        live = [s for s in live if s.shard_index == shard_index]
        if not live:
            raise LauncherError(f"{run.hid} shard {shard_index} isn't running (protops run status {run.hid})")
    if not live:
        raise LauncherError(f"{run.hid} hasn't started: no runner has taken it yet (protops run status {run.hid})")
    if len(live) > 1:
        which = ", ".join(f"{s.shard_index} ({s.hid})" for s in live)
        raise LauncherError(f"{run.hid} has {len(live)} shards running: {which}; pick one with --shard I")
    shard = live[0]
    host = session.get(ComputeHost, shard.runner.host_id)
    if runner:
        if not shard.runner.launch_ref:
            raise LauncherError(f"{shard.runner.hid} runs as a plain process on {host.name}, not in a container: "
                                "there is nothing to open (its output is in its terminal)")
        container = shard.runner.launch_ref
    else:
        if not run.model_image:
            raise LauncherError(f"{run.hid}'s model is a --model-endpoint container you started yourself "
                                f"({run.model_endpoint}): open it with docker exec")
        container = container_name_for(run.hid, shard.hid)
    if shard.runner.launcher == "skypilot" and shard.runner.launch_ref:   # a rented VM: `job/rank`
        return ShellTarget(shard.hid, host.name, "skypilot", "protops-runner" if runner else container,
                           shard.runner.launch_ref)
    if shard.runner.launcher == "ssh" and shard.runner.launch_ref:   # started on the lab box over ssh
        ssh_target, _, runner_container = shard.runner.launch_ref.rpartition(":")
        return ShellTarget(shard.hid, host.name, "ssh", runner_container if runner else container, ssh_target)
    launcher = "local" if host.launcher in THIS_MACHINE else host.launcher
    if launcher == "local" and host.name != (this_host or os.environ.get("RUNNER_HOST") or socket.gethostname()):
        raise LauncherError(f"{shard.hid} runs on {host.name}, not on this machine: run it there, or, if that is "
                            "this machine, give RUNNER_HOST the same name in both places (e.g. the compose "
                            "runner's default is local-docker)")
    if launcher == "ssh":   # a runner started by hand on the lab box: reach the box by name, as you (your ~/.ssh/config)
        return ShellTarget(shard.hid, host.name, "ssh", container, host.name)
    return ShellTarget(shard.hid, host.name, launcher, container)
