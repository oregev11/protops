"""`protops runner run --run RUN-n --n-parallel K`: K child runners for one run.

The parent registers itself (`RNR-n`, no shard of its own), decides how many children it can
start, and spawns each as a full runner process (`runner --run RUN-n --parent <its id>`): its own
`RNR-n`, GPU lease and model container, taking the next free shard, then the next, until none is
left. The parent heartbeats, passes `protops runners stop` and SIGTERM on to its children, and
exits when they have all exited. On SkyPilot the same child command runs once per node
(`num_nodes=K`).

    protops runner run --run RUN-7 --n-parallel 4        # 4 children on 4 GPUs (or 4 CPU children)

    parent RNR-7 ── spawns ─► child RNR-8 (GPU0): SHD-0 → SHD-2 → none left → exit
                          └─► child RNR-9 (GPU1): SHD-1 → SHD-3 → none left → exit
                 parent exits when both have

How many children: at most K, at most the run's unfinished shards, and, for a GPU run, at most as
many as this machine's free GPUs can hold (counting GPUs a dead runner's shard would bring), with a
warning when that is fewer than K. A CPU run gets all K.
"""

import logging
import math
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Protocol

from protops_config.config import protops_user
from protops_config.version import code_version
from protops_core.gpus import detect_gpus, gpu_count
from protops_runner.runner import HEARTBEAT_S, RunnerSetupError, await_gpus, host_traits, resolve_gpu
from protops_wire import RunnerPort
from protops_wire.dto import PrepareReq, RegisterReq

log = logging.getLogger(__name__)


class ChildHandle(Protocol):
    """A running child runner: a `subprocess.Popen`, or a thread wrapper in tests."""

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


def spawn_process(args: list[str]) -> ChildHandle:
    """Start a child runner as its own process (`python -m protops_app.entrypoint runner …`). It
    inherits this process's env (`DATABASE_URL`, `STORAGE_*`, `RUNNER_GPUS`, …) and output."""
    return subprocess.Popen([sys.executable, "-m", "protops_app.entrypoint", "runner", *args])


def plan_children(n_parallel: int, unfinished: int, gpus_per_shard: int, usable_gpus: int) -> tuple[int, str | None]:
    """How many children to start, and a warning when GPUs cap it below `n_parallel`.

    Example:
        >>> plan_children(4, unfinished=10, gpus_per_shard=1, usable_gpus=2)
        (2, 'only 2 GPU(s) free for 4 children: starting 2')
    """
    if n_parallel < 1:
        raise RunnerSetupError(f"--n-parallel must be at least 1, not {n_parallel}")
    k = min(n_parallel, unfinished)
    if gpus_per_shard:
        fits = usable_gpus // gpus_per_shard
        if fits < k:
            if fits == 0:
                raise RunnerSetupError(f"no free GPUs for a child ({gpus_per_shard} per shard, {usable_gpus} free)")
            return fits, f"only {usable_gpus} GPU(s) free for {n_parallel} children: starting {fits}"
    return k, None


class ParentRunner:
    """The parent of `--n-parallel K` child runners for one run. `run()` returns the exit reason
    (`done`, `stopped`, `sigterm`, or `crashed` when a child exited non-zero); a
    `RunnerSetupError` means nothing was registered."""

    def __init__(
        self,
        port: RunnerPort,
        run_id: uuid.UUID,
        n_parallel: int,
        *,
        gpu: str | None = None,
        force: bool = False,
        started_by: str | None = None,
        host: str | None = None,
        devices: list[str] | None = None,
        gpu_type: str | None = None,
        launcher: str = "manual",
        launch_ref: str | None = None,
        spawn: Callable[[list[str]], ChildHandle] = spawn_process,
        heartbeat_s: float = HEARTBEAT_S,
        wait_s: float | None = None,
        hold_on_failure_s: float | None = None,
        max_lifetime_s: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.port, self.run_id, self.n_parallel = port, run_id, n_parallel
        self.gpu_flag, self.force = gpu, force
        self.started_by = started_by or protops_user()
        self.host_name = host or os.environ.get("RUNNER_HOST") or socket.gethostname()
        if devices is None:
            devices, gpu_type = detect_gpus()
        self.devices, self.gpu_type = list(devices), gpu_type
        self.launcher, self.launch_ref, self.spawn, self.heartbeat_s = launcher, launch_ref, spawn, heartbeat_s
        self.wait_s, self._sleep = wait_s, sleep   # --wait: for the first child's GPU, and passed on to the children
        self.hold_on_failure_s = hold_on_failure_s   # passed on: each child holds its own failed shard
        self.max_lifetime_s = max_lifetime_s         # passed on: each child expires on its own
        self.runner_id: uuid.UUID | None = None
        self.hid: str | None = None
        self.children: list[ChildHandle] = []
        self._stop_reason: str | None = None
        self._lock = threading.Lock()

    def run(self) -> str:
        count, warning = self._register()
        if warning:
            log.warning("%s: %s", self.hid, warning)
        log.info("%s started for %s: %d child runner(s)", self.hid, self.run_id, count)
        args = ["--run", str(self.run_id), "--parent", str(self.runner_id),
                *(["--gpu", self.gpu_flag] if self.gpu_flag else []), *(["--force"] if self.force else []),
                *(["--wait", "forever" if math.isinf(self.wait_s) else f"{int(self.wait_s)}s"]
                  if self.wait_s is not None else []),   # another user may take a GPU before a child leases it
                *(["--hold-on-failure", f"{int(self.hold_on_failure_s)}s"] if self.hold_on_failure_s is not None else []),
                *(["--max-lifetime", f"{int(self.max_lifetime_s)}s"] if self.max_lifetime_s is not None else [])]
        with self._lock:
            if self._stop_reason is None:
                self.children = [self.spawn(list(args)) for _ in range(count)]
        reason = "crashed"
        try:
            self._wait_for_children()
            failed = sum(1 for child in self.children if child.poll() != 0)
            if failed and self._stop_reason is None:
                log.error("%s: %d of %d child runner(s) failed; the run may have shards left", self.hid, failed,
                          len(self.children))
                reason = "crashed"
            else:
                reason = self._stop_reason or "done"
        finally:
            self.port.runner_stopped(self.runner_id, exit_reason=reason, last_error=None,
                                     shards_finished=0, final_beat=False)
            log.info("%s stopped: %s", self.hid, reason)
        return reason

    def _register(self) -> tuple[int, str | None]:
        run = self.port.get_run()
        gpu = resolve_gpu(run, self.gpu_flag, self.force, self.devices, self.gpu_type)
        host_id = self.port.prepare(PrepareReq(
            shard_index=None, host_name=self.host_name, devices=self.devices, gpu_type=self.gpu_type,
            launcher=self.launcher, launch_ref=self.launch_ref,
            **host_traits())).host_id
        run_hid, unfinished = run.hid, self.port.claimable_count()
        # Room for at least one child, or refuse naming who holds the GPUs; with --wait the parent
        # registers first (so `runner start` sees it) and heartbeats while it waits.
        def room() -> int:
            if not unfinished:
                return 0
            return await_gpus(self.port, host_id, run_hid, self.host_name, gpu_count(gpu),
                              self.wait_s, sleep=self._sleep,
                              keep_alive=self._keep_alive if self.runner_id is not None else None)

        usable = room() if self.wait_s is None else None
        parent = self.port.register_runner(RegisterReq(
            runner_id=uuid.uuid4(), host_id=host_id, parent_id=None, started_by=self.started_by,
            git_sha=code_version(), launcher=self.launcher, launch_ref=self.launch_ref,
            image=os.environ.get("PROTOPS_RUNNER_IMAGE") or None))
        self.runner_id, self.hid = parent.runner_id, parent.hid
        if usable is None:
            try:
                usable = room()
            except RunnerSetupError as exc:
                self.port.runner_stopped(self.runner_id, exit_reason="stopped", last_error=str(exc),
                                         shards_finished=0, final_beat=False)
                raise
        return plan_children(self.n_parallel, unfinished, gpu_count(gpu), usable)

    def _keep_alive(self) -> None:
        self.port.heartbeat(self.runner_id, active_shards=0, shards_finished=None, check_lost=False)

    def _wait_for_children(self) -> None:
        """Heartbeat until every child has exited; pass a `draining` set on the parent on to them."""
        while any(child.poll() is None for child in self.children):
            status = self.port.heartbeat(self.runner_id, active_shards=0, shards_finished=None,
                                         check_lost=False).status
            if status == "draining" and self._stop_reason is None:
                self._stop_reason = "stopped"
                log.info("%s draining: telling its children", self.hid)
            if self._stop_reason == "stopped":
                # Its own transaction: the heartbeat above locked the shared host row, which each child's
                # heartbeat also takes (after its own row), so holding both here could deadlock.
                self.port.drain_children(self.runner_id)
            alive = [child for child in self.children if child.poll() is None]
            if alive:
                try:
                    alive[0].wait(timeout=self.heartbeat_s)   # the heartbeat's pace
                except subprocess.TimeoutExpired:
                    pass

    def request_stop(self, reason: str = "stopped") -> None:
        """Drain every child: each finishes its current shard and claims no more."""
        with self._lock:
            if self._stop_reason is None:
                self._stop_reason = reason

    def on_sigterm(self, *_) -> None:
        """SIGTERM: pass it on; each child drains and, past its deadline, hands its shard back."""
        self.request_stop("sigterm")
        with self._lock:
            for child in self.children:
                if child.poll() is None:
                    child.terminate()
