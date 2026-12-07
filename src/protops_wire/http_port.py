"""`HttpRunnerPort`: `RunnerPort` over the API.

The runner-side adapter: each method is one HTTP call to a route of `protops_service.routers.runner`, with
the run token in the header, and returns the same models the in-process adapter returns. One contract
suite runs against both.

Example:
    >>> port = HttpRunnerPort(ApiClient("http://api:8000", token))
    >>> port.get_run().hid
    'RUN-7'
"""

import uuid

from protops_wire.client import ApiClient
from protops_wire.dto import (
    Beat, ClaimReply, ClaimReq, CloseMode, CloseReply, CloseReq, CountReply, DrainReply, FinishReq, GpuStatus,
    GpuStatusReq, HeartbeatReq, HoldReply, HoldReq, HoldStatus, ModelLogReq, PageAck, PageReq, PrepareReply, PrepareReq,
    ProtocolInfo, RegisterReq, ReportReq, RunInfo, RunnerIdReq, RunnerInfo, ShardErrorReq, ShardState, StartedReq,
    StartFailedReq, StartInputs, StoppedReq,
)

RUNNER = "/api/v1/runner"


class HttpRunnerPort:
    def __init__(self, client: ApiClient):
        self.client = client

    # ---- setup -----------------------------------------------------------------------
    def ping(self) -> ProtocolInfo:
        return self.client.call("GET", "/api/v1/ping", None, ProtocolInfo)

    def get_run(self) -> RunInfo:
        return self.client.call("GET", f"{RUNNER}/run", None, RunInfo)

    def prepare(self, req: PrepareReq) -> PrepareReply:
        return self.client.call("POST", f"{RUNNER}/prepare", req, PrepareReply)

    def gpu_status(self, host_id: uuid.UUID) -> GpuStatus:
        return self.client.call("POST", f"{RUNNER}/gpu-status", GpuStatusReq(host_id=host_id), GpuStatus)

    def register_runner(self, req: RegisterReq) -> RunnerInfo:
        return self.client.call("POST", f"{RUNNER}/runners", req, RunnerInfo)

    def claimable_count(self) -> int:
        return self.client.call("GET", f"{RUNNER}/claimable", None, CountReply).count

    # ---- liveness --------------------------------------------------------------------
    def heartbeat(self, runner_id: uuid.UUID, *, active_shards: int | None, shards_finished: int | None,
                  check_lost: bool) -> Beat:
        beat = self.client.call("POST", f"{RUNNER}/runners/{runner_id}/heartbeat",
                                HeartbeatReq(active_shards=active_shards, shards_finished=shards_finished,
                                             check_lost=check_lost), Beat)
        if beat.token:   # the old token is more than half used up: use the fresh one from now on
            self.client.set_token(beat.token)
        return beat

    def runner_stopped(self, runner_id: uuid.UUID, *, exit_reason: str, last_error: str | None,
                       shards_finished: int, final_beat: bool) -> None:
        self.client.call("POST", f"{RUNNER}/runners/{runner_id}/stopped",
                         StoppedReq(exit_reason=exit_reason, last_error=last_error, shards_finished=shards_finished,
                                    final_beat=final_beat))

    def drain_children(self, parent_id: uuid.UUID) -> int:
        return self.client.call("POST", f"{RUNNER}/runners/{parent_id}/drain-children", None, DrainReply).drained

    def shard_error(self, runner_id: uuid.UUID, shard_id: uuid.UUID, message: str) -> None:
        self.client.call("POST", f"{RUNNER}/runners/{runner_id}/errors", ShardErrorReq(shard_id=shard_id, message=message))

    # ---- claims ----------------------------------------------------------------------
    def claim(self, runner_id: uuid.UUID, *, shard_index: int | None, gpus_per_shard: int) -> ClaimReply:
        return self.client.call("POST", f"{RUNNER}/runners/{runner_id}/claim",
                                ClaimReq(shard_index=shard_index, gpus_per_shard=gpus_per_shard), ClaimReply)

    def shard_state(self, shard_id: uuid.UUID) -> ShardState:
        return self.client.call("GET", f"{RUNNER}/shards/{shard_id}", None, ShardState)

    def close_shard(self, runner_id: uuid.UUID, shard_id: uuid.UUID, mode: CloseMode, *,
                    keep_gpus: bool) -> CloseReply:
        return self.client.call("POST", f"{RUNNER}/shards/{shard_id}/close",
                                CloseReq(runner_id=runner_id, mode=mode, keep_gpus=keep_gpus), CloseReply)

    # ---- holding a failed shard's model for inspection -------------------------------
    def begin_hold(self, runner_id: uuid.UUID, shard_id: uuid.UUID, seconds: float) -> HoldReply:
        return self.client.call("POST", f"{RUNNER}/runners/{runner_id}/hold",
                                HoldReq(shard_id=shard_id, seconds=seconds), HoldReply)

    def hold_status(self, runner_id: uuid.UUID) -> bool:
        return self.client.call("GET", f"{RUNNER}/runners/{runner_id}/hold", None, HoldStatus).holding

    def end_hold(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> None:
        self.client.request("DELETE", f"{RUNNER}/runners/{runner_id}/hold", params={"shard_id": str(shard_id)})

    # ---- starting a shard ------------------------------------------------------------
    def start_inputs(self, shard_id: uuid.UUID) -> StartInputs:
        return self.client.call("GET", f"{RUNNER}/shards/{shard_id}/inputs", None, StartInputs)

    def started(self, shard_id: uuid.UUID, req: StartedReq) -> ShardState:
        return self.client.call("POST", f"{RUNNER}/shards/{shard_id}/started", req, ShardState)

    def start_failed(self, shard_id: uuid.UUID, req: StartFailedReq) -> None:
        self.client.call("POST", f"{RUNNER}/shards/{shard_id}/start-failed", req)

    def restart_shard(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> ShardState:
        return self.client.call("POST", f"{RUNNER}/shards/{shard_id}/restart", RunnerIdReq(runner_id=runner_id),
                                ShardState)

    def mark_cancelled(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> ShardState:
        return self.client.call("POST", f"{RUNNER}/shards/{shard_id}/cancelled", RunnerIdReq(runner_id=runner_id),
                                ShardState)

    def set_model_log(self, shard_id: uuid.UUID, uri: str) -> None:
        self.client.call("PUT", f"{RUNNER}/shards/{shard_id}/model-log", ModelLogReq(uri=uri))

    # ---- driving a shard -------------------------------------------------------------
    def accept_page(self, shard_id: uuid.UUID, req: PageReq) -> PageAck:
        return self.client.call("POST", f"{RUNNER}/shards/{shard_id}/pages", req, PageAck)

    def finish_shard(self, shard_id: uuid.UUID, req: FinishReq) -> ShardState:
        return self.client.call("POST", f"{RUNNER}/shards/{shard_id}/finish", req, ShardState)

    def refresh_report(self, log_uri: str | None) -> None:
        self.client.call("POST", f"{RUNNER}/report", ReportReq(log_uri=log_uri))
