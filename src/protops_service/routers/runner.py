"""The runner's routes: `RunnerPort` over HTTP.

Every route is one `RunnerService` method (one server transaction), reached with a run token
(`Authorization: Bearer prt1.…`); the token names the run, so a runner can only ever act on its own.
`GET /api/v1/ping` is open. Errors are the `PortError` family mapped to HTTP statuses (`install_error_handlers`:
404 `NotFound`, 409 `Conflict`, 403 `Forbidden`, 401 `Unauthorized`, 426 `ProtocolMismatch`, 400 other).

This file holds the setup and liveness routes, the claim, close and hold routes and the
start and drive routes: start inputs, started / failed, restart, cancel, pages, finish, report.
"""

import logging
import uuid

from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import sessionmaker

from protops_catalog.api import get_session_factory, get_storage_backend
from protops_config.config import ApiAuthConfig
from protops_service.registries import get_image_registry
from protops_service.runner_service import RunnerService, check_server
from protops_service.tokens import RunScope, TokenError, get_auth_config, refresh_if_due, run_scope
from protops_storage import StorageBackend
from protops_wire import MIN_PROTOCOL_VERSION, PROTOCOL_VERSION
from protops_wire.dto import (
    Beat, ClaimReply, ClaimReq, CloseReply, CloseReq, CountReply, DrainReply, FinishReq, GpuStatus, GpuStatusReq,
    HeartbeatReq, HoldReply, HoldReq, HoldStatus, ModelLogReq, PageAck, PageReq, PrepareReply, PrepareReq, ProtocolInfo,
    RegisterReq, ReportReq, RunInfo, RunnerIdReq, RunnerInfo, ShardErrorReq, ShardState, StartedReq, StartFailedReq,
    StartInputs, StoppedReq,
)
from protops_wire.errors import (
    Conflict, Forbidden, NotFound, PortError, ProtocolMismatch, ServerNotConfigured, TooBusy, Unauthorized,
)

log = logging.getLogger(__name__)


def check_protocol(x_protops_protocol: int | None = Header(default=None)) -> None:
    """426 when the runner's protocol version is outside what this server speaks (a missing header is accepted)."""
    if x_protops_protocol is not None and not MIN_PROTOCOL_VERSION <= x_protops_protocol <= PROTOCOL_VERSION:
        raise ProtocolMismatch(f"this server speaks protocol {MIN_PROTOCOL_VERSION}..{PROTOCOL_VERSION}, "
                               f"the runner sent {x_protops_protocol}: use a runner image of the same release")


router = APIRouter(prefix="/api/v1", dependencies=[Depends(check_protocol)])


def service(scope: RunScope = Depends(run_scope), factory: sessionmaker = Depends(get_session_factory),
            storage: StorageBackend = Depends(get_storage_backend),
            image_registry=Depends(get_image_registry)) -> RunnerService:
    """The service for the run the request's token names."""
    return RunnerService(factory, scope.run_id, storage, image_registry[0])


STATUSES = {NotFound: 404, Conflict: 409, Forbidden: 403, Unauthorized: 401, ProtocolMismatch: 426,
            ServerNotConfigured: 503, TooBusy: 429, PortError: 400}


def install_error_handlers(app: FastAPI) -> None:
    """Answer a `PortError` raised by a route with its HTTP status and `{"detail": message}`."""
    def handler_for(status: int):
        async def handle(request: Request, exc: PortError) -> JSONResponse:
            retry = getattr(exc, "retry_after_s", None)
            return JSONResponse({"detail": str(exc)}, status_code=status, headers={"Retry-After": str(retry)} if retry else None)
        return handle

    for exc_type, status in STATUSES.items():
        app.add_exception_handler(exc_type, handler_for(status))

    async def server_error(request: Request, exc: Exception) -> JSONResponse:
        log.exception("%s %s failed", request.method, request.url.path)
        return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)

    app.add_exception_handler(Exception, server_error)   # the runner gets the reason, not a bare "Internal Server Error"


@router.get("/ping", response_model=ProtocolInfo)
def ping(factory: sessionmaker = Depends(get_session_factory), storage: StorageBackend = Depends(get_storage_backend)):
    return check_server(factory, storage)


@router.get("/runner/run", response_model=RunInfo)
def get_run(svc: RunnerService = Depends(service)):
    return svc.get_run()


@router.post("/runner/prepare", response_model=PrepareReply)
def prepare(req: PrepareReq, svc: RunnerService = Depends(service)):
    return svc.prepare(req)


@router.post("/runner/gpu-status", response_model=GpuStatus)
def gpu_status(req: GpuStatusReq, svc: RunnerService = Depends(service)):
    return svc.gpu_status(req.host_id)


@router.post("/runner/runners", response_model=RunnerInfo)
def register_runner(req: RegisterReq, svc: RunnerService = Depends(service)):
    return svc.register_runner(req)


@router.get("/runner/claimable", response_model=CountReply)
def claimable(svc: RunnerService = Depends(service)):
    return CountReply(count=svc.claimable_count())


@router.post("/runner/runners/{runner_id}/heartbeat", response_model=Beat)
def heartbeat(runner_id: uuid.UUID, req: HeartbeatReq, scope: RunScope = Depends(run_scope),
              svc: RunnerService = Depends(service), config: ApiAuthConfig = Depends(get_auth_config)):
    beat = svc.heartbeat(runner_id, active_shards=req.active_shards, shards_finished=req.shards_finished,
                         check_lost=req.check_lost)
    try:   # a run outlives its token: hand over a fresh one once less than half is left
        beat.token = refresh_if_due(scope.token, config)
    except TokenError:
        pass
    return beat


@router.post("/runner/runners/{runner_id}/stopped", status_code=204)
def runner_stopped(runner_id: uuid.UUID, req: StoppedReq, svc: RunnerService = Depends(service)):
    svc.runner_stopped(runner_id, exit_reason=req.exit_reason, last_error=req.last_error,
                       shards_finished=req.shards_finished, final_beat=req.final_beat)
    return Response(status_code=204)


@router.post("/runner/runners/{runner_id}/drain-children", response_model=DrainReply)
def drain_children(runner_id: uuid.UUID, svc: RunnerService = Depends(service)):
    return DrainReply(drained=svc.drain_children(runner_id))


@router.post("/runner/runners/{runner_id}/errors", status_code=204)
def shard_error(runner_id: uuid.UUID, req: ShardErrorReq, svc: RunnerService = Depends(service)):
    svc.shard_error(runner_id, req.shard_id, req.message)
    return Response(status_code=204)


@router.post("/runner/runners/{runner_id}/claim", response_model=ClaimReply)
def claim(runner_id: uuid.UUID, req: ClaimReq, svc: RunnerService = Depends(service)):
    return svc.claim(runner_id, shard_index=req.shard_index, gpus_per_shard=req.gpus_per_shard)


@router.get("/runner/shards/{shard_id}", response_model=ShardState)
def shard_state(shard_id: uuid.UUID, svc: RunnerService = Depends(service)):
    return svc.shard_state(shard_id)


@router.post("/runner/shards/{shard_id}/close", response_model=CloseReply)
def close_shard(shard_id: uuid.UUID, req: CloseReq, svc: RunnerService = Depends(service)):
    return svc.close_shard(req.runner_id, shard_id, req.mode, keep_gpus=req.keep_gpus)


@router.post("/runner/runners/{runner_id}/hold", response_model=HoldReply)
def begin_hold(runner_id: uuid.UUID, req: HoldReq, svc: RunnerService = Depends(service)):
    return svc.begin_hold(runner_id, req.shard_id, req.seconds)


@router.get("/runner/runners/{runner_id}/hold", response_model=HoldStatus)
def hold_status(runner_id: uuid.UUID, svc: RunnerService = Depends(service)):
    return HoldStatus(holding=svc.hold_status(runner_id))


@router.delete("/runner/runners/{runner_id}/hold", status_code=204)
def end_hold(runner_id: uuid.UUID, shard_id: uuid.UUID, svc: RunnerService = Depends(service)):
    svc.end_hold(runner_id, shard_id)
    return Response(status_code=204)


@router.get("/runner/shards/{shard_id}/inputs", response_model=StartInputs)
def start_inputs(shard_id: uuid.UUID, svc: RunnerService = Depends(service)):
    return svc.start_inputs(shard_id)


@router.post("/runner/shards/{shard_id}/started", response_model=ShardState)
def started(shard_id: uuid.UUID, req: StartedReq, svc: RunnerService = Depends(service)):
    return svc.started(shard_id, req)


@router.post("/runner/shards/{shard_id}/start-failed", status_code=204)
def start_failed(shard_id: uuid.UUID, req: StartFailedReq, svc: RunnerService = Depends(service)):
    svc.start_failed(shard_id, req)
    return Response(status_code=204)


@router.post("/runner/shards/{shard_id}/restart", response_model=ShardState)
def restart_shard(shard_id: uuid.UUID, req: RunnerIdReq, svc: RunnerService = Depends(service)):
    return svc.restart_shard(req.runner_id, shard_id)


@router.post("/runner/shards/{shard_id}/cancelled", response_model=ShardState)
def mark_cancelled(shard_id: uuid.UUID, req: RunnerIdReq, svc: RunnerService = Depends(service)):
    return svc.mark_cancelled(req.runner_id, shard_id)


@router.put("/runner/shards/{shard_id}/model-log", status_code=204)
def set_model_log(shard_id: uuid.UUID, req: ModelLogReq, svc: RunnerService = Depends(service)):
    svc.set_model_log(shard_id, req.uri)
    return Response(status_code=204)


@router.post("/runner/shards/{shard_id}/pages", response_model=PageAck)
def accept_page(shard_id: uuid.UUID, req: PageReq, svc: RunnerService = Depends(service)):
    return svc.accept_page(shard_id, req)


@router.post("/runner/shards/{shard_id}/finish", response_model=ShardState)
def finish_shard(shard_id: uuid.UUID, req: FinishReq, svc: RunnerService = Depends(service)):
    return svc.finish_shard(shard_id, req)


@router.post("/runner/report", status_code=204)
def refresh_report(req: ReportReq, svc: RunnerService = Depends(service)):
    svc.refresh_report(req.log_uri)
    return Response(status_code=204)

