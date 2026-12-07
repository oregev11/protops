"""`RunnerPort`: everything a runner asks of the server.

One port is bound to one run. Every method is **one server transaction** (the same statements, in
the same lock order, a runner issues against Postgres today), takes and returns the models of
`dto.py`, and is safe to repeat: the HTTP client retries it after a lost response. Two adapters
implement it: `LocalRunnerPort` (in-process, over a session; `protops_service`) and `HttpRunnerPort`
(over the API; this package). A runner is written against the port only, so it never imports
the database (K8, `tests/protops_runner/test_k8_boundaries.py`).

Control flow is a return value, never an exception: a lost claim comes back as `Beat.lost` or
`PageAck.status == "lost"`. `errors.PortError` is for real failures.

Example:
    >>> beat = port.heartbeat(runner.runner_id, active_shards=1, shards_finished=0, check_lost=True)
    >>> beat.lost
    False
"""

import uuid
from typing import Protocol, runtime_checkable

from protops_wire.dto import (
    Beat, ClaimReply, CloseMode, CloseReply, FinishReq, GpuStatus, HoldReply, PageAck, PageReq, PrepareReply,
    PrepareReq, ProtocolInfo, RegisterReq, RunInfo, RunnerInfo, ShardState, StartedReq, StartFailedReq, StartInputs,
)


@runtime_checkable
class RunnerPort(Protocol):
    # ---- setup -----------------------------------------------------------------------
    def ping(self) -> ProtocolInfo:
        """The server answers, its DB and storage work, and which protocol versions it speaks."""

    def get_run(self) -> RunInfo:
        """The run this port is bound to."""

    def prepare(self, req: PrepareReq) -> PrepareReply:
        """Register this machine (a compute host) and, for `--shard i` on a failed shard, reset it to `queued`."""

    def gpu_status(self, host_id: uuid.UUID) -> GpuStatus:
        """GPUs usable on `host_id` right now, and who holds the rest (expires stale leases as a side effect)."""

    def register_runner(self, req: RegisterReq) -> RunnerInfo:
        """Register this runner; repeating the same `runner_id` returns the same runner."""

    def claimable_count(self) -> int:
        """Shards of the run a runner could still claim."""

    # ---- liveness --------------------------------------------------------------------
    def heartbeat(self, runner_id: uuid.UUID, *, active_shards: int | None, shards_finished: int | None,
                  check_lost: bool) -> Beat:
        """Refresh the runner and its leases on the server's clock; a counter that is `None` is left as it is.
        With `check_lost`, a runner whose own beat had gone stale gets `lost=True` and is not revived."""

    def runner_stopped(self, runner_id: uuid.UUID, *, exit_reason: str, last_error: str | None,
                       shards_finished: int, final_beat: bool) -> None:
        """Final counters (unless the claim was lost, `final_beat=False`), then status `stopped`."""

    def drain_children(self, parent_id: uuid.UUID) -> int:
        """Set a parent runner's running children to `draining`; returns how many. Its own transaction."""

    def shard_error(self, runner_id: uuid.UUID, shard_id: uuid.UUID, message: str) -> None:
        """A runner could not drive the shard (`message` is the error text): note it as the runner's last error
        and fail the shard, and so its run, if it never got past `queued`."""

    # ---- claims ----------------------------------------------------------------------
    def claim(self, runner_id: uuid.UUID, *, shard_index: int | None, gpus_per_shard: int) -> ClaimReply:
        """Lease the GPUs and claim the run's next free shard in one transaction. Repeating it returns the
        shard this runner already holds (replay), never a second one."""

    def shard_state(self, shard_id: uuid.UUID) -> ShardState:
        """The shard and its run as the server sees them now."""

    def close_shard(self, runner_id: uuid.UUID, shard_id: uuid.UUID, mode: CloseMode, *,
                    keep_gpus: bool) -> CloseReply:
        """End this runner's claim: `finished`, `handed_back` (drain) or `lost`; release the GPUs unless kept."""

    # ---- holding a failed shard's model for inspection -------------------------------
    def begin_hold(self, runner_id: uuid.UUID, shard_id: uuid.UUID, seconds: float) -> HoldReply: ...

    def hold_status(self, runner_id: uuid.UUID) -> bool:
        """True while the hold is on (decided on the server's clock; `run cancel` ends it early)."""

    def end_hold(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> None:
        """Clear the hold, then release the shard's GPUs (in that order)."""

    # ---- starting a shard ------------------------------------------------------------
    def start_inputs(self, shard_id: uuid.UUID) -> StartInputs:
        """The shard's raw items for bleaching. `Conflict` unless the shard is `queued`."""

    def started(self, shard_id: uuid.UUID, req: StartedReq) -> ShardState:
        """The model is up: record the endpoint and what bleaching did, mark the shard running (or succeeded)."""

    def start_failed(self, shard_id: uuid.UUID, req: StartFailedReq) -> None:
        """Fail the shard, or the whole run when `req.run_wide`."""

    def restart_shard(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> ShardState:
        """A taken-over shard with no model to adopt: delete its partial output and queue it again."""

    def mark_cancelled(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> ShardState:
        """A taken-over shard that was `cancelling`: finish the cancel."""

    def set_model_log(self, shard_id: uuid.UUID, uri: str) -> None:
        """Remember where the shard's model log lives."""

    # ---- driving a shard -------------------------------------------------------------
    def accept_page(self, shard_id: uuid.UUID, req: PageReq) -> PageAck:
        """Write one result page exactly once (compare-and-set on the cursor) with progress, roll-up and report."""

    def finish_shard(self, shard_id: uuid.UUID, req: FinishReq) -> ShardState:
        """Close a shard as succeeded, failed, cancelled, released or crashed, with its final report."""

    def refresh_report(self, log_uri: str | None) -> None:
        """Re-render the run's report (a failed poll changed the log)."""
