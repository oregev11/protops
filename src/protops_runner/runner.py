"""`protops runner run --run RUN-n`: serve one run on this machine.

In v1 **a runner serves exactly one run**, chosen by id. It works through that run's shards one
after another and exits when nothing is left for it. `--n-parallel K` starts K of these as child
runners instead (`protops_runner.parallel.ParentRunner`).

    protops runner run --run RUN-7                  # every unfinished shard of RUN-7, then exit
    protops runner run --run RUN-7 --shard 2        # only shard 2 (a failed one is re-run)
    protops runner run --run RUN-7 --gpu A100 --force   # override the run's GPU
    protops runner run --run RUN-7 --n-parallel 4   # 4 shards at once, as 4 child runners (parallel.py)

On start it checks the GPU (the run's, or `--gpu`: a different one needs `--force`; GPUs this
machine doesn't have are an error even then), registers the machine (`HST-n`, its GPUs from
`RUNNER_GPUS` / `RUNNER_GPU_TYPE` or `nvidia-smi`) and itself (`RNR-n`). Then, per shard: lease the
GPUs it needs (none for CPU), claim the next free shard, start its model next to itself
(`LocalDockerProvider`) and drive it (`run_orchestrator`). A heartbeat thread keeps it alive in
the DB.

A shard taken over from a dead runner gets its model **adopted** if it still runs here; with no
model to adopt (another machine, or the container is gone) the shard is **restarted**: its partial
outputs are deleted and a fresh model redoes it, so every item is still written once (decision
"a", 2026-10-11).

Stopping (`runners.exit_reason`):
- `done`: the run has no shard left for it.
- `stopped`: `protops runners stop` set it `draining`: finish the current shard, claim no more.
- `sigterm`: the same drain; after `RUNNER_DRAIN_TIMEOUT_S` the shard still going is handed back.
- `max_lifetime`: `--max-lifetime` ran out (a rented machine): the shard still going is handed back at
  once (its cursor kept, another runner resumes it) and the runner exits.
- `lost_claim`: its own heartbeat went stale (a laptop that slept): it writes nothing more; if
  nobody took its shard over, it stops the model and hands the shard back, and exits.
- `crashed`: the runner loop itself failed.
"""

import argparse
import functools
import logging
import math
import os
import signal
import socket
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone


from protops_compute import Compute, ComputeProvider, EndpointProvider, LocalDockerProvider, container_name_for
from protops_config.config import protops_user
from protops_config.version import code_version
from protops_core.gpus import detect_gpus, gpu_count, gpu_matches, parse_gpu
from protops_core.durations import parse_duration
from protops_launchers.base import localhost_alias
from protops_runner.modellog import ModelLogPump, model_log_key
from protops_orchestrator.orchestrator import RELEASED, run_orchestrator
from protops_orchestrator.runlog import RunLog
from protops_job_maker import start_job
from protops_storage import StorageBackend
from protops_wire import RunnerPort
from protops_wire.compat import check_compatible
from protops_wire.errors import PortError, Unauthorized
from protops_wire.dto import ClaimedShard, PrepareReq, RegisterReq, RunInfo

log = logging.getLogger(__name__)

HEARTBEAT_S = 5.0               # well inside protops_db.workloads.RUNNER_ALIVE_S
POLL_S = 2.0                    # between attempts while this machine's GPUs are busy
DRAIN_TIMEOUT_S = 20.0          # after SIGTERM: then hand back what's still running (RUNNER_DRAIN_TIMEOUT_S)


class RunnerSetupError(ValueError):
    """The runner can't serve this run here (wrong or missing GPU, bad shard): nothing was registered."""


def host_traits(env: dict = os.environ) -> dict:
    """What a rented machine says about its price, for its `compute_hosts` row (spend):
    `RUNNER_INSTANCE_TYPE`, `RUNNER_SPOT` (`1`/`true`), `RUNNER_USD_PER_HOUR`. The cloud launchers set them;
    a laptop or lab box sets none.

    Example:
        >>> host_traits({"RUNNER_SPOT": "1", "RUNNER_USD_PER_HOUR": "0.35", "RUNNER_INSTANCE_TYPE": "g4dn.xlarge"})
        {'instance_type': 'g4dn.xlarge', 'spot': True, 'usd_per_hour': 0.35}
    """
    price = env.get("RUNNER_USD_PER_HOUR")
    return {"instance_type": env.get("RUNNER_INSTANCE_TYPE") or None,
            "spot": (env.get("RUNNER_SPOT") or "").lower() in ("1", "true", "yes"),
            "usd_per_hour": float(price) if price else None}


def resolve_gpu(run: RunInfo, gpu_flag: str | None, force: bool, devices: list[str], gpu_type: str | None) -> str | None:
    """The GPU this runner will give the run's shards: the run's own, or `--gpu`. A
    `--gpu` that doesn't satisfy the run needs `--force`; GPUs this machine doesn't have are an
    error even with it, since forcing can't create hardware. Raises `RunnerSetupError`.

    Example:
        >>> resolve_gpu(run, None, False, ["0"], "A10G")      # run.gpu == 'A10G'
        'A10G'
    """
    gpu = parse_gpu(gpu_flag) if gpu_flag else run.gpu
    if gpu_flag and not gpu_matches(run.gpu, gpu) and not force:
        raise RunnerSetupError(f"{run.hid} asks for gpu {run.gpu or 'none (cpu)'}, not --gpu {gpu or 'cpu'}: "
                               "pass --force to run it anyway")
    needed = gpu_count(gpu)
    if needed > len(devices):
        raise RunnerSetupError(f"{run.hid} needs {needed} GPU(s) ({gpu}); this machine has {len(devices)}"
                               + ("" if force else " (--force can't change that)"))
    kind = None if gpu in (None, "any") else gpu.split(":")[0]
    if kind and gpu_type and not (gpu_type == kind or gpu_type.startswith(f"{kind}-")):
        raise RunnerSetupError(f"{run.hid} needs {kind} GPUs; this machine has {gpu_type} (set RUNNER_GPU_TYPE if "
                               "that's wrong)")
    return gpu


def provider_for(run: RunInfo, shard: ClaimedShard, devices: list[str], runner_hid: str | None) -> ComputeProvider:
    """Where this shard's model runs: the run's image as a sibling container on the leased GPUs
    (`LocalDockerProvider`), or the container a `--model-endpoint` run named (`EndpointProvider`;
    a localhost URL typed on the laptop reaches the host from a runner container through
    `PROTOPS_LOCALHOST_ALIAS`)."""
    if run.model_image:
        return LocalDockerProvider(container_name_for(run.hid, shard.hid), devices=devices, shard_id=str(shard.id),
                                   run_hid=run.hid, shard_hid=shard.hid, runner_hid=runner_hid)
    return EndpointProvider(localhost_alias(run.model_endpoint, os.environ.get("PROTOPS_LOCALHOST_ALIAS")))


def drive_shard(
    port: RunnerPort, storage: StorageBackend, claim: ClaimedShard, runner_id: uuid.UUID, runner_hid: str,
    should_stop: Callable[[], bool], provider_factory: Callable[..., ComputeProvider] = provider_for,
    compute_factory: Callable[[ComputeProvider], Compute] = Compute, hold_on_failure_s: float | None = None,
) -> str:
    """Drive one claimed shard to the end; returns its final status, or `RELEASED` when it stopped
    with the shard still going.

    A `queued` shard is started (`start_job`, which bleaches its items with the model's own recipe;
    one with nothing left to send ends `succeeded` at once). A shard already `running` was taken over: its model
    is adopted if it still answers here (not bleached again: it has its inputs), and the
    orchestrator resumes from the shard's cursor. With no model to adopt the shard is restarted
    (`restart_shard`: partial outputs deleted) and started fresh, bleaching again; a `cancelling`
    one is simply cancelled.

    Example:
        >>> drive_shard(port, storage, claim, runner.id, "RNR-5", should_stop=lambda: False)
        'succeeded'
    """
    run = claim.run
    compute = compute_factory(provider_factory(run, claim, claim.devices, runner_hid))
    if claim.status != "queued":
        endpoint = compute.provider.adopt()
        if endpoint is not None:
            log.info("%s: took over %s, adopted its model at %s; resuming from cursor %s",
                     run.hid, claim.hid, endpoint, claim.result_cursor or "0")
            return _orchestrate(port, storage, compute, claim, endpoint, runner_id, should_stop, hold_on_failure_s)
        if claim.status == "cancelling":
            port.mark_cancelled(runner_id, claim.id)
            return "cancelled"
        log.warning("%s: took over %s with no model to adopt: restarting it (its %d written items are redone)",
                    run.hid, claim.hid, claim.processed_count)
        port.restart_shard(runner_id, claim.id)
    run_log = RunLog(run.hid)   # the orchestrator's log only starts at its first poll: this one covers the start
    try:
        with run_log.attached():
            endpoint = start_job(port, claim.id, runner_id, compute_factory=lambda _: compute)
    except Exception as exc:  # it never came up: keep what it said before it was torn down, and ours
        _keep_startup_logs(port, storage, compute.provider, claim)
        _keep_runner_log(port, storage, run_log, claim, exc)
        raise
    if endpoint is None:  # bleaching skipped every item: nothing was sent, the shard is done
        log.info("%s: %s has nothing to send after bleaching (%d skipped); done", run.hid, claim.hid,
                 len((port.shard_state(claim.id).prep or {}).get("skipped") or []))
        return "succeeded"
    return _orchestrate(port, storage, compute, claim, endpoint, runner_id, should_stop, hold_on_failure_s)


def await_gpus(port: RunnerPort, host_id: uuid.UUID, run_hid: str,
               host_name: str, needed: int, wait_s: float | None, *, sleep: Callable[[float], None] = time.sleep,
               poll_s: float = POLL_S, clock: Callable[[], float] = time.monotonic,
               keep_alive: Callable[[], None] | None = None) -> int:
    """Until `needed` GPUs are usable on this host (free, or leased by a dead runner of this run),
    return how many are. Without `wait_s` (`--wait`) a busy host is a `RunnerSetupError` naming who
    holds its GPUs; with it, wait (logging the holders) up to `wait_s` seconds (`inf` = forever),
    then the same error. A CPU run (`needed` 0) never waits.

    Example:
        >>> await_gpus(port, host.id, "RUN-9", "lab-1", 1, wait_s=None)
        RunnerSetupError: RUN-9 needs 1 free GPU(s) on lab-1; 0 free: GPU0 RNR-8 (alice, RUN-8), GPU1 RNR-9 (alice, RUN-8)
    """
    deadline, logged = clock() + (wait_s or 0), None
    while True:
        status = port.gpu_status(host_id)   # free GPUs plus a killed runner's, which come with its shard
        usable, holders = status.usable, status.holders if status.usable < needed else ""
        if usable >= needed:
            return usable
        if wait_s is None or clock() >= deadline:
            waited = f" (waited {wait_s:.0f}s; --wait longer?)" if wait_s else " (--wait to wait for one)"
            raise RunnerSetupError(f"{run_hid} needs {needed} free GPU(s) on {host_name}; {usable} free: {holders}{waited}")
        if holders != logged:   # once per change, not every poll
            log.info("%s: waiting for %d GPU(s) on %s; held by %s", run_hid, needed, host_name, holders)
            logged = holders
        if keep_alive is not None:   # a registered runner heartbeats while it waits, so it doesn't look dead
            keep_alive()
        sleep(poll_s)


def _orchestrate(port: RunnerPort, storage: StorageBackend, compute: Compute, claim: ClaimedShard, endpoint: str,
                 runner_id: uuid.UUID, should_stop: Callable[[], bool], hold_on_failure_s: float | None = None) -> str:
    """The orchestrator loop for the shard, with its model's output streaming into storage."""
    pump = _follow_model_log(port, storage, compute.provider, claim)
    try:
        return run_orchestrator(port, storage, compute, claim.id, endpoint, runner_id=runner_id,
                                should_stop=should_stop, hold_on_failure_s=hold_on_failure_s)
    finally:
        if pump is not None:
            pump.stop()


def _keep_startup_logs(port: RunnerPort, storage: StorageBackend, provider: ComputeProvider, claim: ClaimedShard) -> None:
    """A model that failed before it was up (a bad import, CUDA init, never healthy) was torn down
    by `Compute.submit`; its last output (`final_logs`) becomes the shard's model log."""
    lines = getattr(provider, "final_logs", None)
    if not lines:
        return
    try:
        uri = storage.put(model_log_key(claim.run.hid, claim.hid), "".join(f"{l}\n" for l in lines).encode(),
                          "text/plain")
        port.set_model_log(claim.id, uri)
    except Exception:
        log.warning("%s: could not keep %s's startup logs", claim.run.hid, claim.hid, exc_info=True)


def _keep_runner_log(port: RunnerPort, storage: StorageBackend, run_log: RunLog, claim: ClaimedShard,
                     exc: Exception) -> None:
    """The runner's side of a shard that failed to start: `RUN.log_uri`, so `run logs --runner` has something."""
    try:
        with run_log.attached():
            log.error("%s: %s did not start: %s", claim.run.hid, claim.hid, exc)
        port.refresh_report(run_log.publish(storage))
    except Exception:
        log.warning("%s: could not keep the runner log of %s", claim.run.hid, claim.hid, exc_info=True)


def _follow_model_log(port: RunnerPort, storage: StorageBackend, provider: ComputeProvider,
                      claim: ClaimedShard) -> ModelLogPump | None:
    """Stream the model container's output into storage, when this runner started it
    (a `--model-endpoint` container is someone else's: its logs are theirs)."""
    if not hasattr(provider, "logs"):
        return None
    pump = ModelLogPump(lambda: provider.logs(follow=True, timestamps=True), storage,
                        model_log_key(claim.run.hid, claim.hid))
    port.set_model_log(claim.id, pump.start())
    return pump


class Runner:
    """One runner process for one run: checks the GPU, registers, heartbeats, and drives
    the run's shards one after another until none is left. `run()` returns the exit reason; a
    `RunnerSetupError` from it means nothing was registered."""

    def __init__(
        self,
        storage: StorageBackend,
        run_id: uuid.UUID,
        *,
        port: RunnerPort,
        shard_index: int | None = None,
        gpu: str | None = None,
        force: bool = False,
        started_by: str | None = None,
        host: str | None = None,
        devices: list[str] | None = None,
        gpu_type: str | None = None,
        parent_id: uuid.UUID | None = None,
        launcher: str = "manual",
        launch_ref: str | None = None,
        drive: Callable[..., str] = drive_shard,
        heartbeat_s: float = HEARTBEAT_S,
        poll_s: float = POLL_S,
        drain_timeout_s: float = DRAIN_TIMEOUT_S,
        wait_s: float | None = None,
        hold_on_failure_s: float | None = None,
        max_lifetime_s: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.storage, self.run_id = storage, run_id
        self.max_lifetime_s = max_lifetime_s   # --max-lifetime: seconds from start, then hand back and exit
        self.port = port
        self.wait_s = wait_s   # --wait: seconds to wait for a free GPU at start (inf = forever), None = refuse
        self.hold_on_failure_s = hold_on_failure_s   # --hold-on-failure: keep a failed shard's model this long
        if drive is drive_shard:
            drive = functools.partial(drive_shard, hold_on_failure_s=hold_on_failure_s)
        self.shard_index, self.gpu_flag, self.force = shard_index, gpu, force
        self.started_by = started_by or protops_user()
        self.host_name = host or os.environ.get("RUNNER_HOST") or socket.gethostname()
        if devices is None:
            devices, gpu_type = detect_gpus()
        self.devices, self.gpu_type = list(devices), gpu_type
        self.parent_id, self.launcher, self.launch_ref, self.drive = parent_id, launcher, launch_ref, drive
        self.heartbeat_s, self.poll_s, self.drain_timeout_s, self._sleep = heartbeat_s, poll_s, drain_timeout_s, sleep
        self.runner_id: uuid.UUID | None = None
        self.host_id: uuid.UUID | None = None
        self.hid: str | None = None
        self.gpus_per_shard = 0
        self._finished = 0
        self._driving = False                   # a shard is being driven right now (for `active_shards`)
        self._stop_reason: str | None = None   # set once: `stopped` (draining) or `sigterm`
        self._release = threading.Event()       # hand the current shard back instead of finishing it
        self._lost = threading.Event()          # own heartbeat went stale: write nothing more
        self._done = threading.Event()

    # ---- lifecycle -------------------------------------------------------------------

    def run(self) -> str:
        self._register()
        log.info("%s started on %s for %s (gpus %s%s)", self.hid, self.host_name, self.run_id,
                 ",".join(self.devices) or "none", f", shard {self.shard_index}" if self.shard_index is not None else "")
        beat = threading.Thread(target=self._beat_loop, name=f"{self.hid}-heartbeat", daemon=True)
        beat.start()
        expiry = threading.Timer(self.max_lifetime_s, self.expire) if self.max_lifetime_s is not None else None
        if expiry:
            expiry.daemon = True
            expiry.start()
        reason, error = "crashed", None
        try:
            reason = self._loop()
        except Exception as exc:
            log.exception("%s: runner loop crashed", self.hid)
            error = f"runner crashed: {exc}"
        finally:
            self._done.set()
            if expiry:
                expiry.cancel()
            beat.join(timeout=self.heartbeat_s + 1)
            self.port.runner_stopped(self.runner_id, exit_reason=reason, last_error=error,   # final counters, then
                                     shards_finished=self._finished, final_beat=reason != "lost_claim")  # stopped
            log.info("%s stopped: %s (%d shards finished)", self.hid, reason, self._finished)
        return reason

    def _register(self) -> None:
        """Check the run and the GPU, re-open a failed `--shard`, then register host and runner."""
        run = self.port.get_run()
        gpu = resolve_gpu(run, self.gpu_flag, self.force, self.devices, self.gpu_type)
        self.gpus_per_shard = gpu_count(gpu)
        if self.shard_index is not None:
            shard = next((s for s in run.shards if s.shard_index == self.shard_index), None)
            if shard is None:
                raise RunnerSetupError(f"{run.hid} has no shard {self.shard_index} (it has {run.n_shards})")
            if shard.status == "failed":   # `prepare` reopens it, in the same transaction as the host
                log.info("%s: re-running failed shard %d (%s)", run.hid, self.shard_index, shard.hid)
        host_id = self.port.prepare(PrepareReq(
            shard_index=self.shard_index, host_name=self.host_name, devices=self.devices, gpu_type=self.gpu_type,
            launcher=self.launcher, launch_ref=self.launch_ref,
            **host_traits())).host_id
        # Without --wait a busy host refuses before anything is registered; with it the runner registers
        # first, so `runner start` sees it come up and `runners list` shows it waiting.
        if self.wait_s is None:
            await_gpus(self.port, host_id, run.hid, self.host_name, self.gpus_per_shard, None)
        runner = self.port.register_runner(RegisterReq(
            runner_id=uuid.uuid4(), host_id=host_id, parent_id=self.parent_id, started_by=self.started_by,
            git_sha=code_version(), launcher=self.launcher, launch_ref=self.launch_ref,
            image=os.environ.get("PROTOPS_RUNNER_IMAGE") or None))
        self.host_id, self.runner_id, self.hid = host_id, runner.runner_id, runner.hid
        if self.wait_s is not None:
            try:
                await_gpus(self.port, host_id, run.hid, self.host_name, self.gpus_per_shard,
                           self.wait_s, sleep=self._sleep, poll_s=self.poll_s, keep_alive=self._keep_alive)
            except RunnerSetupError as exc:   # gave up waiting: it never claimed anything
                self.port.runner_stopped(self.runner_id, exit_reason="stopped", last_error=str(exc),
                                         shards_finished=0, final_beat=False)
                raise

    def _keep_alive(self) -> None:
        self.port.heartbeat(self.runner_id, active_shards=0, shards_finished=None, check_lost=False)

    def request_stop(self, reason: str = "stopped") -> None:
        """Drain: claim nothing new; finish the current shard. Safe to call from a signal handler."""
        if self._stop_reason is None:
            self._stop_reason = reason
            log.info("%s draining (%s): no new claims", self.hid, reason)

    def release_now(self) -> None:
        """Hand the current shard back at its next poll (claim `released`) and stop: another runner
        resumes it. (Without the stop, this runner would just claim it again.)"""
        self.request_stop(self._stop_reason or "stopped")
        self._release.set()

    def expire(self) -> None:
        """`--max-lifetime` is up: claim nothing more and hand the shard still going back now."""
        log.warning("%s: max lifetime reached: handing back its shard and exiting", self.hid)
        self.request_stop("max_lifetime")
        self._release.set()

    def on_sigterm(self, *_) -> None:
        """SIGTERM: drain now, and hand back the shard still running after `drain_timeout_s`."""
        self.request_stop("sigterm")
        timer = threading.Timer(self.drain_timeout_s, self.release_now)
        timer.daemon = True
        timer.start()

    # ---- the shard loop --------------------------------------------------------------

    def _loop(self) -> str:
        while True:
            if self._lost.is_set():
                return "lost_claim"
            if self._stop_reason is not None:
                return self._stop_reason
            claimed = self._claim()
            if claimed == "nothing":
                return "done"
            if claimed == "busy":   # its GPUs are leased by another runner for now
                self._sleep(self.poll_s)
                continue
            result = self._drive(claimed)
            self._close(claimed, result)
            if self.shard_index is not None:
                return "lost_claim" if self._lost.is_set() else (self._stop_reason or "done")

    def _claim(self) -> ClaimedShard | str:
        """Lease the GPUs a shard needs and claim the run's next free shard with them. With not
        enough free GPUs, still take over a dead runner's shard whose GPUs are on this host (they
        move to this runner). Returns the claim, `'busy'` or `'nothing'`."""
        reply = self.port.claim(self.runner_id, shard_index=self.shard_index, gpus_per_shard=self.gpus_per_shard)
        if reply.kind != "claimed":
            return reply.kind
        log.info("%s claimed %s on gpus %s", self.hid, reply.claim.hid, ",".join(reply.claim.devices) or "none (cpu)")
        return reply.claim

    def _drive(self, claim: ClaimedShard) -> str:
        self._driving = True
        try:
            return self.drive(self.port, self.storage, claim, self.runner_id, self.hid, self._should_stop)
        except Exception as exc:   # start_job / run_orchestrator marked the shard failed; anything earlier didn't
            log.exception("%s: %s failed", self.hid, claim.hid)
            self.port.shard_error(self.runner_id, claim.id, str(exc))
            return "failed"
        finally:
            self._driving = False

    def _should_stop(self) -> bool:
        return self._release.is_set() or self._lost.is_set()

    def _close(self, claim: ClaimedShard, result: str) -> None:
        """After a shard: a finished one closes its claim and gives its GPUs back. One handed back
        (drain) keeps its GPUs, since its model still runs there. One whose claim was lost is
        handed back with its model stopped, unless another runner already owns it."""
        state = self.port.shard_state(claim.id)
        held = result == "failed" and self.hold_on_failure_s is not None and state.model_endpoint is not None
        if result != RELEASED:
            self.port.close_shard(self.runner_id, claim.id, "finished", keep_gpus=held)   # a held model keeps its GPU
            self._finished += 1                                                           # until the hold ends (`_hold`)
        elif self._lost.is_set():
            if state.owner_runner_id == self.runner_id:
                provider_for(claim.run, claim, claim.devices, self.hid).teardown(state.model_endpoint)
                self.port.close_shard(self.runner_id, claim.id, "lost", keep_gpus=False)
        else:
            self.port.close_shard(self.runner_id, claim.id, "handed_back", keep_gpus=True)
        log.info("%s: %s %s", self.hid, claim.hid, result if result != RELEASED else "handed back")
        if held:
            self._hold(claim)

    def _hold(self, claim: ClaimedShard) -> None:
        """`--hold-on-failure`: keep the failed shard's model, and its GPU, up for
        `hold_on_failure_s` so `protops run shell` can look inside; then stop it and free the GPU.
        `run cancel` / `runners stop --now` end the hold early (they clear `holding_until`); so does
        losing the claim. The runner heartbeats as usual meanwhile, which keeps the GPU lease alive."""
        hold = self.port.begin_hold(self.runner_id, claim.id, self.hold_on_failure_s)
        log.info("%s: holding %s's model until %s for inspection: protops run shell %s --shard %d "
                 "(protops run cancel %s ends the hold)", self.hid, claim.hid, hold.until.astimezone().strftime("%H:%M:%S"),
                 hold.run_hid, hold.shard_index, hold.run_hid)
        while not (self._release.is_set() or self._lost.is_set()):
            if not self.port.hold_status(self.runner_id):
                break
            self._sleep(self.poll_s)
        provider_for(claim.run, claim, claim.devices, self.hid).teardown(self.port.shard_state(claim.id).model_endpoint)
        self.port.end_hold(self.runner_id, claim.id)
        log.info("%s: hold on %s ended: its model is stopped and its GPU free", self.hid, claim.hid)

    def _beat_loop(self) -> None:
        while not self._done.wait(self.heartbeat_s):
            try:
                beat = self.port.heartbeat(self.runner_id, active_shards=int(self._driving),
                                           shards_finished=self._finished, check_lost=True)
                if beat.lost:   # slept past the deadline: never beat again
                    log.warning("%s: heartbeat went stale (machine asleep?): stopping", self.hid)
                    self._lost.set()
                    return
                status = beat.status
                if status == "draining":
                    self.request_stop("stopped")
            except Exception:
                log.exception("%s: heartbeat failed", self.hid)


# ---- command line -------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The runner's flags, shared by `protops runner run` and the image's `runner` role."""
    parser.add_argument("--run", required=True, metavar="RUN-n", help="the run to serve (required)")
    parser.add_argument("--shard", type=int, metavar="I", help="only this shard; a failed one is re-run")
    parser.add_argument("--gpu", metavar="TYPE[:N]", help="override the run's GPU (needs --force if it differs)")
    parser.add_argument("--force", action="store_true", help="run with --gpu even though the run asked for another")
    parser.add_argument("--n-parallel", type=int, metavar="K",
                        help="run K shards at once, as K child runners, each on its own GPUs (default 1)")
    parser.add_argument("--hold-on-failure", metavar="DURATION",
                        help="a shard fails: keep its model (and GPU) up this long, e.g. 30m, for `run shell`")
    parser.add_argument("--max-lifetime", metavar="DURATION",
                        help="a rented machine's cap (e.g. 4h): then hand the shard back and exit (`max_lifetime`)")
    parser.add_argument("--spot", action="store_true", help="cloud launchers: rent spot VMs (the runner itself ignores it)")
    parser.add_argument("--spot-wait", metavar="DURATION",
                        help="with --spot: let the start wait this long (e.g. 12h) for spot capacity; the API cancels it "
                             "after that (the runner itself ignores it)")
    parser.add_argument("--start-by", metavar="ISO_TIME", help=argparse.SUPPRESS)   # set by the API from --spot-wait
    parser.add_argument("--wait", nargs="?", const="forever", metavar="DURATION",
                        help="no free GPU on this machine: wait for one (up to DURATION, e.g. 30m) instead of refusing")
    parser.add_argument("--parent", help=argparse.SUPPRESS)   # set by a --n-parallel parent on its children


def runner_from_args(args, storage: StorageBackend, resolve_run: Callable[[str], uuid.UUID],
                     port_for: Callable[[uuid.UUID], RunnerPort]):
    """Build a `Runner`, or a `ParentRunner` for `--n-parallel K` > 1 (`--shard` implies one),
    from parsed `add_arguments` flags and env-only config. `port_for(run_id)` makes the port to the server."""
    check_start_by(getattr(args, "start_by", None))
    launcher = os.environ.get("PROTOPS_LAUNCHER", "manual")
    launch_ref = _launch_ref()
    wait_s = wait_seconds(getattr(args, "wait", None))
    hold_s = _duration(getattr(args, "hold_on_failure", None), "--hold-on-failure")
    lifetime_s = _duration(getattr(args, "max_lifetime", None), "--max-lifetime")
    if (args.n_parallel or 1) != 1 and args.shard is None:
        from protops_runner.parallel import ParentRunner

        run_id = resolve_run(args.run)
        return ParentRunner(port_for(run_id), run_id, args.n_parallel, gpu=args.gpu, force=args.force,
                            launcher=launcher, launch_ref=launch_ref, wait_s=wait_s, hold_on_failure_s=hold_s,
                            max_lifetime_s=lifetime_s)
    run_id = resolve_run(args.run)
    return Runner(
        storage, run_id, port=port_for(run_id), shard_index=args.shard, gpu=args.gpu, force=args.force,
        parent_id=uuid.UUID(args.parent) if args.parent else None, launcher=launcher, launch_ref=launch_ref,
        drain_timeout_s=float(os.environ.get("RUNNER_DRAIN_TIMEOUT_S", DRAIN_TIMEOUT_S)), wait_s=wait_s,
        hold_on_failure_s=hold_s, max_lifetime_s=lifetime_s,
    )


def check_start_by(value: str | None, now: datetime | None = None) -> None:
    """`--start-by` (set by the API from `--spot-wait`): a start that waited for spot past its deadline must not run. The API
    cancels the wait itself; this covers capacity that arrives after the deadline but before the API looked.

    Example:
        >>> check_start_by("2026-11-01T12:00:00+00:00", now=datetime(2026, 11, 1, 13, tzinfo=timezone.utc))
        Traceback (most recent call last):
        RunnerSetupError: this start waited for spot capacity past its deadline (2026-11-01T12:00:00+00:00): not running. ...
    """
    if value is None:
        return
    try:
        deadline = datetime.fromisoformat(value)
    except ValueError:
        raise RunnerSetupError(f"--start-by: {value!r} is not an ISO time") from None
    if (now or datetime.now(timezone.utc)) > deadline:
        raise RunnerSetupError(f"this start waited for spot capacity past its deadline ({value}): not running. "
                               "Start it again if you still want it (`protops runner start --run RUN-n --spot --spot-wait 12h`)")


def _duration(value: str | None, flag: str) -> float | None:
    if value is None:
        return None
    try:
        return float(parse_duration(value))
    except ValueError as exc:
        raise RunnerSetupError(f"{flag}: {exc}") from None


def wait_seconds(value: str | None) -> float | None:
    """`--wait` as seconds: absent → None (refuse), bare `--wait` → forever, `--wait 30m` → 1800.

    Example:
        >>> wait_seconds(None), wait_seconds("forever"), wait_seconds("30m")
        (None, inf, 1800.0)
    """
    if value is None:
        return None
    if value == "forever":
        return math.inf
    try:
        return float(parse_duration(value))
    except ValueError as exc:
        raise RunnerSetupError(f"--wait: {exc}") from None


def check_api(port: RunnerPort, env: dict = os.environ) -> RunInfo:
    """Refuse to start on a machine that cannot use the
    API with its run token, saying what to fix, instead of failing later mid-shard. Pings the server (it answers
    and speaks a compatible protocol), then reads this token's run (the token is valid for it). Returns the run."""
    where, url = env.get("RUNNER_HOST") or socket.gethostname(), env.get("PROTOPS_API_URL", "the API")
    try:
        info = port.ping()
    except PortError as exc:
        raise RunnerSetupError(f"{where} can't reach the API ({url}): {_first_line(exc)}. "
                               "Check PROTOPS_API_URL on this machine") from None
    try:
        check_compatible(info)
        return port.get_run()
    except Unauthorized as exc:
        raise RunnerSetupError(f"the API refused this runner's token: {_first_line(exc)}. It may have expired or be "
                               "for another server: start the runner again with `protops runner start`") from None
    except PortError as exc:
        raise RunnerSetupError(f"{where} can't use the API ({url}): {_first_line(exc)}") from None


def _first_line(exc: Exception) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0]


def _launch_ref() -> str | None:
    """How to reach this runner: what its launcher said (`PROTOPS_LAUNCH_REF`), else, in a
    container (e.g. the compose `runner`), its container id, which is its hostname."""
    if os.environ.get("PROTOPS_LAUNCH_REF"):
        return os.environ["PROTOPS_LAUNCH_REF"]
    return socket.gethostname() if os.path.exists("/.dockerenv") else None


def run_runner(runner: Runner) -> str:
    """Run in the foreground with SIGTERM draining, logging to stdout; returns the exit reason."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per /results poll would bury the runner's own
    signal.signal(signal.SIGTERM, runner.on_sigterm)
    return runner.run()
