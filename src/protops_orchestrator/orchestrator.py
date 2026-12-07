"""protops-orchestrator: the per-shard loop inside a runner.

A runner (`protops_runner.runner`) runs one `Orchestrator` per claimed shard, in that
slot's thread. Each loop iteration, in order:

1. **Cancellation**: re-read the RUN and shard rows. `cancelling` (set by
   `protops run cancel`, possibly from another machine) → best-effort
   teardown, final report, `cancelled`, exit. No OS signals involved.
   `should_stop` (the runner draining with `--now`, past its SIGTERM deadline)
   ends the loop with the shard still running: `RELEASED`, another runner resumes it.
2. **Poll** `/results` from the shard's `result_cursor` and hand the page to the server
   (`RunnerPort.accept_page`), which writes its rows + progress in **one transaction**.
   That transaction first locks the shard row and checks the runner still owns it: a
   runner whose shard was taken over writes nothing more (`RELEASED`), and a page the
   server already has is acknowledged without being written again, so every page is
   written once.
   The cursor only advances once the page is committed; the run's counts are the
   roll-up of its shards. `done` → shard and run `succeeded` + teardown.
3. **Crash detection**: a failed poll (connection error, timeout, 5xx) is
   logged and counted; `max_failures` in a row → best-effort teardown,
   `error_summary`, `failed`. Any successful poll resets the count. A model
   whose own task raised (`ModelRunFailedError`) fails at once, with its error.
4. **Report + log**: re-render the live HTML report and re-upload the full
   run log (`runlog.RunLog`), each to one fixed storage key
   (`RUN.report_uri` / `RUN.log_uri`, set from the first poll on). Every run
   keeps its log, whatever its final status.

Waits `poll_interval_s` between polls, backing off (x1.5, up to
`max_interval_s`) while pages come back empty or polls fail.
"""

import logging
import time
import uuid
from collections.abc import Callable

from protops_compute import Compute, ModelClient, ModelEndpointError, ModelRunFailedError
from protops_core.statuses import TERMINAL_RUN_STATUSES
from protops_core.durations import format_duration
from protops_orchestrator.runlog import RunLog
from protops_prep import outcome as prep_outcome
from protops_storage import StorageBackend
from protops_wire import RunnerPort
from protops_wire.dto import FinishReq, PageReq

log = logging.getLogger(__name__)

# Contract-level defaults, named once so the code and the docs can't drift.
# What `Orchestrator.run` returns when it stopped driving a shard that is still going: not a status.
RELEASED = "released"
POLL_INTERVAL_S = 2.0      # between polls while items are flowing
MAX_INTERVAL_S = 10.0      # backoff ceiling while pages are empty or polls fail
BACKOFF_FACTOR = 1.5
CRASH_THRESHOLD = 5        # consecutive failed polls before the run is marked failed


class Orchestrator:
    def __init__(
        self,
        port: RunnerPort,
        storage: StorageBackend,
        compute: Compute,
        shard_id: uuid.UUID,
        model_endpoint: str,
        *,
        runner_id: uuid.UUID,
        poll_interval_s: float = POLL_INTERVAL_S,
        max_interval_s: float = MAX_INTERVAL_S,
        max_failures: int = CRASH_THRESHOLD,
        sleep: Callable[[float], None] = time.sleep,
        run_log: RunLog | None = None,
        should_stop: Callable[[], bool] = lambda: False,
        hold_on_failure_s: float | None = None,
    ):
        self.port = port
        self.hold_on_failure_s = hold_on_failure_s  # a failed shard keeps its model up this long
        self.storage = storage
        self.compute = compute
        self.shard_id = shard_id
        run = port.get_run()
        self.run_id, self.run_hid = run.id, run.hid
        self.shard_hid = next(s.hid for s in run.shards if s.id == shard_id)
        self.runner_id = runner_id  # pages are written only while this runner owns the shard
        self.should_stop = should_stop
        self.endpoint = model_endpoint
        self.client: ModelClient = compute.client_factory(model_endpoint)
        self.poll_interval_s = poll_interval_s
        self.max_interval_s = max_interval_s
        self.max_failures = max_failures
        self._sleep = sleep
        self.run_log = run_log or RunLog(self.run_hid)
        self._failures = 0
        self._last_ack = None   # the server's answer to the last page: its statuses and the run's produced count

    def run(self) -> str:
        """Loop until the shard is terminal; returns its final status, or `RELEASED` when it
        stopped driving a shard that is still going (taken over, or handed back)."""
        with self.run_log.attached():
            return self._loop()

    def _loop(self) -> str:
        self._log(f"orchestrator started for {self.shard_hid} at {self.endpoint}")
        self._log_bleaching()
        interval = self.poll_interval_s
        while True:
            state = self.port.shard_state(self.shard_id)   # the rows may be changed by other processes
            if "cancelling" in (state.run_status, state.shard_status):
                return self._finish("cancelled", "cancelled by user")
            if state.shard_status != "running":
                return state.shard_status
            if state.run_status in TERMINAL_RUN_STATUSES:  # ended from outside (e.g. cancelled directly)
                return state.run_status
            if self.should_stop():
                return self._release("handed back: another runner of the run resumes it from its cursor")

            try:
                items = self.poll_once(state.result_cursor or "0")
            except ModelRunFailedError as exc:  # the model's own code raised: retrying won't help
                return self._finish("failed", f"model failed: {exc.model_error} "
                                              f"(its output: protops run logs {self.run_hid} --model)")
            except ModelEndpointError as exc:  # raised by the poll itself, before any write
                self._failures += 1
                self._log(f"poll failed ({self._failures}/{self.max_failures}): {exc}")
                if self._failures >= self.max_failures:
                    summary = f"model container unreachable: {self.max_failures} consecutive failed polls ({exc})"
                    return self._finish("failed", summary)
                self.port.refresh_report(self.run_log.publish(self.storage))
                items = 0
            else:
                if items is None:
                    return self._release("no longer this runner's to write (taken over, or its heartbeat went "
                                         "stale): stopped writing")
                self._failures = 0
                if self._last_ack.shard_status == "succeeded":
                    return self._finish("succeeded", f"done: {self._last_ack.run_produced_count:,} produced")

            interval = self.poll_interval_s if items else min(interval * BACKOFF_FACTOR, self.max_interval_s)
            self._sleep(interval)

    def poll_once(self, cursor: str) -> int | None:
        """One `/results` poll from `cursor`, handed to the server to write (rows, progress and report in one
        transaction). Returns the item count, or None — nothing written — when this runner no longer owns the shard."""
        page = self.client.results(cursor)
        ack = self.port.accept_page(self.shard_id, PageReq(
            runner_id=self.runner_id, from_cursor=cursor, items=page.items, next_cursor=page.next_cursor,
            done=page.done, produced_count=page.produced_count, total_expected=page.total_expected,
            log_uri=self.run_log.publish(self.storage)))
        if ack.status == "lost":
            return None
        for problem in ack.problems:
            self._log(problem)
        self._last_ack = ack
        return len(page.items)

    def _finish(self, status: str, message: str) -> str:
        """Terminal path shared by done / cancelled / crashed: teardown, log, final report. A failed
        shard under `--hold-on-failure` keeps its model: its runner tears it down when the hold ends."""
        held = status == "failed" and self.hold_on_failure_s is not None
        if not held:
            self.compute.teardown(self.endpoint)  # best-effort: the model container may already be gone
        self._log(message)
        if held:
            self._log(f"model kept for inspection for {format_duration(self.hold_on_failure_s)} (--hold-on-failure): "
                      f"protops run shell {self.run_hid} --shard {self._shard_index()}; `protops run cancel "
                      f"{self.run_hid}` ends the hold")
        self.port.finish_shard(self.shard_id, FinishReq(
            runner_id=self.runner_id, mode=status, message=message, log_uri=self.run_log.publish(self.storage)))
        return status

    def _release(self, message: str) -> str:
        """Stop driving a shard that is still going (no teardown: its model may be adopted)."""
        self._log(message)
        self.port.finish_shard(self.shard_id, FinishReq(
            runner_id=self.runner_id, mode="released", message=message, log_uri=self.run_log.publish(self.storage)))
        return RELEASED

    def _shard_index(self) -> int:
        return next(s.shard_index for s in self.port.get_run().shards if s.id == self.shard_id)

    def _log_bleaching(self) -> None:
        """Copy what bleaching did to this shard's items when it started (the run's recipe + the
        shard's notes and skips) into this process's run log, so the published log always has it,
        even after a restart."""
        prep = prep_outcome.merge(self.port.get_run().prep, [self.port.shard_state(self.shard_id).prep])
        if not prep:
            return
        self._log(f"bleaching: {prep_outcome.summary(prep)}")
        for line in prep_outcome.detail_lines(prep):
            self._log(f"bleaching: {line}")

    def _log(self, message: str) -> None:
        log.info("run %s: %s", self.run_id, message)  # collected into the run log by `self.run_log`


def run_orchestrator(
    port: RunnerPort, storage: StorageBackend, compute: Compute, shard_id: uuid.UUID, model_endpoint: str, *,
    runner_id: uuid.UUID, **options
) -> str:
    """Drive one shard to the end (`Orchestrator.run`). If the loop itself crashes, the shard (and
    so the run) is marked `failed` with the error and the run log is published, then the error is
    re-raised: a shard never stays `running` with no trace.

    Example:
        >>> run_orchestrator(port, storage, Compute(provider), shard.id, endpoint, runner_id=runner.id)
        'succeeded'
    """
    run_log = RunLog(port.get_run().hid)
    with run_log.attached():
        try:
            return Orchestrator(port, storage, compute, shard_id, model_endpoint, runner_id=runner_id,
                                run_log=run_log, **options).run()
        except Exception as exc:
            log.exception("shard %s: orchestrator crashed", shard_id)
            _mark_crashed(port, storage, shard_id, runner_id, f"orchestrator crashed: {exc}", run_log)
            raise


def _mark_crashed(port: RunnerPort, storage: StorageBackend, shard_id: uuid.UUID, runner_id: uuid.UUID, summary: str,
                  run_log: RunLog) -> None:
    """Best effort: never hide the original error behind one from here. The server commits the status
    first, so a run never stays `running` even when the log can't be published (e.g. the crash was storage itself)."""
    try:
        log_uri = None
        try:
            log_uri = run_log.publish(storage)
        except Exception:
            log.exception("shard %s: could not publish the run log", shard_id)
        port.finish_shard(shard_id, FinishReq(runner_id=runner_id, mode="crashed", message=summary, log_uri=log_uri))
    except Exception:
        log.exception("shard %s: could not mark the crashed shard failed", shard_id)
