"""Run-level routes for users.

    POST /api/v1/runs/{RUN-n | uuid}/runner-token   -> {"token", "run_id", "run_hid", "expires_in_s"}
    POST /api/v1/runs/{run}/start                   -> 202 {"launch_ref", "launcher"}   start ONE runner
    GET  /api/v1/runs/{run}/launch?launch_ref=…     -> {"alive", "runners", "logs"}      did it come up?
    GET  /api/v1/runs/{run}/spot-prices             -> {"text"}   what spot costs now + the spot quota
    POST /api/v1/runs/clear                         -> {"cleared": n}   hide every finished run from the Workloads page
    POST /api/v1/runs/{run}/clear                   -> {"cleared": 0|1}  hide one finished run; 409 if it is not finished

This is the one place a credential for a GPU machine is made. It wants the user's credential (the shared API
key, or a local-only server): a run token cannot mint one, not even for its own run. The launchers call it when
they start a runner, so the machine gets a token for that run and nothing else.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from protops_catalog.api import get_session
from protops_config.apikey import RUN_TOKEN_PREFIX
from protops_config.config import ApiAuthConfig, LaunchConfig
from protops_db.handles import HandleError, format_handle, get_by_handle, is_handle
from protops_db.models import TERMINAL_RUN_STATUSES, Run
from protops_db.runs import InvalidRunTransitionError, clear_runs
from protops_launchers import get_launcher
from protops_launchers.spotprice import get_spot_prices
from protops_service import launch as launching
from protops_service.tokens import TokenError, get_auth_config, mint
from protops_dashboard.query import read_only_snapshot
from protops_service import reads
from protops_catalog.api import get_storage_backend
from protops_service.views.logs import read_sources
from protops_storage import StorageBackend, StorageObjectNotFoundError
from protops_service import control, prepping, submitting
from protops_compute.image_registry import Unchecked
from protops_service.registries import get_image_registry
from protops_job_maker import reproduce as reproducing
from protops_wire.dto import BuildReply, ModelsReply, LaunchStatus, PrepReq, ReproduceReq, LogEntry, LogsReply, ResultReply, ShellTargetReply, StartRunReply, StartRunReq, StatusReply, SubmitReply, SubmitReq, TextReply, TokenReply

router = APIRouter(prefix="/api/v1/runs")
runners_router = APIRouter(prefix="/api/v1")   # /runners and /snapshot: not about one run


def not_a_run_token(request: Request) -> None:
    """403 for a caller holding a run token: only a user may make a credential for a machine."""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer ") and header[7:].startswith(RUN_TOKEN_PREFIX):
        raise HTTPException(status_code=403, detail="a run token cannot mint another; use the API key")


def get_launch_config() -> LaunchConfig:
    """The API's launcher settings (a dependency, so tests replace it)."""
    return LaunchConfig.from_env()


def get_launcher_for():
    """How a launcher is looked up by name (a dependency, so tests use a fake one)."""
    return get_launcher


def run_not_found(ref: str, why: Exception | None = None) -> HTTPException:
    """404 for a run that does not exist, said once: `no run RUN-99 (protops run list shows the runs)`.

    Example:
        >>> run_not_found("RUN-99", HandleError("no run RUN-99")).detail
        'no run RUN-99 (protops run list shows the runs)'
        >>> run_not_found("SEQ-1", HandleError("SEQ-1 is a sequence, not a run")).detail
        'SEQ-1 is a sequence, not a run'
    """
    text = str(why) if why is not None else f"no run {ref}"
    return HTTPException(status_code=404, detail=text + (" (protops run list shows the runs)" if text.startswith("no run") else ""))


def find_run(session: Session, ref: str) -> Run:
    try:
        row = get_by_handle(session, ref, expected="RUN") if is_handle(ref) else session.get(Run, uuid.UUID(ref))
    except HandleError as exc:
        raise run_not_found(ref, exc) from None
    except ValueError:   # not a uuid either
        raise run_not_found(ref) from None
    if row is None:
        raise run_not_found(ref)
    return row


@router.post("/{run}/start", response_model=StartRunReply, status_code=202, dependencies=[Depends(not_a_run_token)])
def start_runner(run: str, req: StartRunReq, session: Session = Depends(get_session),
                 auth: ApiAuthConfig = Depends(get_auth_config), launch: LaunchConfig = Depends(get_launch_config),
                 launcher_for=Depends(get_launcher_for), image_registry=Depends(get_image_registry)):
    """Start one runner for the run with the launcher this API is set up with; poll `/launch` for it to register."""
    return launching.start_runner(session, find_run(session, run), req.runner_args, req.started_by, auth, launch,
                                  launcher_for, image_registry[0])


def get_spot_prices_for():
    """How a cloud's spot prices are looked up (a dependency, so tests use a fake one)."""
    return get_spot_prices


@router.get("/{run}/spot-prices", response_model=TextReply, dependencies=[Depends(not_a_run_token)])
def spot_prices(run: str, max_lifetime: str | None = None, session: Session = Depends(get_session),
                launch: LaunchConfig = Depends(get_launch_config), launcher_for=Depends(get_launcher_for),
                spot_prices_for=Depends(get_spot_prices_for)):
    """`runner start --spot --dry-run`: what spot costs right now for this run's GPU and the account's spot quota. Rents nothing."""
    return TextReply(text=launching.spot_price_text(find_run(session, run), launch, max_lifetime, launcher_for, spot_prices_for))


@router.get("/{run}/launch", response_model=LaunchStatus, dependencies=[Depends(not_a_run_token)])
def launch_status(run: str, launch_ref: str, session: Session = Depends(get_session),
                  launch: LaunchConfig = Depends(get_launch_config), launcher_for=Depends(get_launcher_for)):
    return launching.launch_status(session, find_run(session, run), launch_ref, launch, launcher_for)


@router.delete("/{run}/launch", response_model=TextReply, dependencies=[Depends(not_a_run_token)])
def stop_launch(run: str, launch_ref: str, session: Session = Depends(get_session),
                launch: LaunchConfig = Depends(get_launch_config), launcher_for=Depends(get_launcher_for)):
    """Stop a started launch that never came up (its VMs end); `stopped: false` text when there was nothing to stop."""
    stopped = launching.stop_launch(find_run(session, run), launch_ref, launch, launcher_for)
    return TextReply(text=f"stopped {launch_ref}" if stopped else f"nothing to stop for {launch_ref}")


@router.post("", response_model=SubmitReply, status_code=201, dependencies=[Depends(not_a_run_token)])
def submit_run(req: SubmitReq, session: Session = Depends(get_session), storage: StorageBackend = Depends(get_storage_backend),
               image_registry=Depends(get_image_registry)):
    """`protops run submit`: write the run the CLI resolved. Starts nothing. 422 with the reason when the request is invalid."""
    try:
        registry, host = image_registry
        return submitting.submit_run(session, storage, req, registry, host)
    except ValueError as exc:   # SubmitError, InputError, GpuSpecError: nothing was written
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/prep", response_model=TextReply, dependencies=[Depends(not_a_run_token)])
def prep_run(req: PrepReq, session: Session = Depends(get_session), storage: StorageBackend = Depends(get_storage_backend)):
    """`protops run prep`: what bleaching would do to these inputs for this model. Keeps nothing. 422 with the reason when invalid."""
    try:
        return TextReply(text=prepping.prep_text(session, storage, req))
    except ValueError as exc:   # SubmitError, InputError: nothing was kept
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/{run}/build", response_model=BuildReply, dependencies=[Depends(not_a_run_token)])
def run_build(run: str, session: Session = Depends(get_session), image_registry=Depends(get_image_registry)):
    """What `protops run reproduce` needs to know about the run's images, and whether the model image is still there."""
    return reproducing.build_info(session, find_run(session, run), image_registry[0])


@router.post("/{run}/reproduce", response_model=SubmitReply, status_code=201, dependencies=[Depends(not_a_run_token)])
def reproduce_run(run: str, req: ReproduceReq, session: Session = Depends(get_session)):
    """The same run again: a new queued run with the original's inputs, shards, parameters and pinned model. Starts nothing."""
    try:
        copy = reproducing.copy_run(session, find_run(session, run), model_image=req.model_image,
                                    build_record=req.build_record, submitted_by=req.submitted_by,
                                    git_sha=req.code_version)
    except ValueError as exc:   # SubmitError
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    session.commit()
    return SubmitReply(run_id=copy.id, hid=format_handle(copy), n_shards=copy.n_shards, gpu=copy.gpu)


@router.get("", response_model=TextReply, dependencies=[Depends(not_a_run_token)])
def list_runs(status: str | None = None, model: str | None = None, session: Session = Depends(get_session)):
    """`protops run list`, as text."""
    return TextReply(text=reads.runs_text(session, status, model))


@router.get("/{run}/status", response_model=StatusReply, dependencies=[Depends(not_a_run_token)])
def run_status(run: str, session: Session = Depends(get_session), launch: LaunchConfig = Depends(get_launch_config),
               launcher_for=Depends(get_launcher_for)):
    """`protops run status` as text, with what `run wait` needs. A `--spot-wait` that ran out is cancelled here."""
    row = find_run(session, run)
    notice = launching.cancel_overdue_spot_wait(session, row, launch, launcher_for)
    reply = reads.status_reply(session, row)
    if notice:
        reply.text += f"\nnote:    {notice}"
    return reply


@router.get("/{run}/logs", response_model=LogsReply, dependencies=[Depends(not_a_run_token)])
def run_logs(run: str, shard: int | None = None, model_only: bool = False, runner_only: bool = False,
             session: Session = Depends(get_session), storage: StorageBackend = Depends(get_storage_backend)):
    """The run's log sources (the runner's, each shard's model) read from storage, for `protops run logs`."""
    row = find_run(session, run)
    if shard is not None and shard not in {s.shard_index for s in row.shards}:
        raise HTTPException(status_code=404, detail=f"{row.hid} has no shard {shard} (it has {len(row.shards)})")
    ended = row.status in TERMINAL_RUN_STATUSES   # decided before the logs are read: their last lines come before it ends
    sources = read_sources(storage, row, model=not runner_only, runner=not model_only, shard_index=shard)
    return LogsReply(ended=ended, sources={name: [LogEntry(time=line.time, text=line.text) for line in lines]
                                           for name, lines in sources.items()})


@router.get("/{run}/result", response_model=ResultReply, dependencies=[Depends(not_a_run_token)])
def run_result(run: str, format: str = "fasta", session: Session = Depends(get_session)):
    """`protops run result`: the data, and the notes for stderr."""
    return reads.result_reply(session, find_run(session, run), format)


@router.post("/{run}/cancel", response_model=TextReply, dependencies=[Depends(not_a_run_token)])
def cancel_run(run: str, session: Session = Depends(get_session), launch: LaunchConfig = Depends(get_launch_config),
               launcher_for=Depends(get_launcher_for)):
    """`protops run cancel`: 409 when the run is over and holds nothing. Also stops the machines a launcher rented for it."""
    found = find_run(session, run)
    return TextReply(text=control.cancel_text(session, found, lambda: launching.stop_run_launches(found, launch, launcher_for)))


@router.get("/{run}/shell-target", response_model=ShellTargetReply, dependencies=[Depends(not_a_run_token)])
def shell_target(run: str, runner: bool = False, shard: int | None = None, this_host: str | None = None,
                 session: Session = Depends(get_session)):
    """Which container `protops run shell` opens; the CLI does the opening, on its own machine or over ssh."""
    return control.shell_target(session, find_run(session, run), runner, shard, this_host)


@runners_router.post("/runners/{runner}/stop", response_model=TextReply, dependencies=[Depends(not_a_run_token)])
def stop_runner(runner: str, now: bool = False, session: Session = Depends(get_session), launcher_for=Depends(get_launcher_for)):
    """`protops runners stop RNR-n [--now]`; with `now` the API's launcher stops the container."""
    return TextReply(text=control.stop_runner_text(session, runner, now, launcher_for))


@runners_router.get("/structures/{handle}/file", dependencies=[Depends(not_a_run_token)])
def structure_file(handle: str, session: Session = Depends(get_session),
                   storage: StorageBackend = Depends(get_storage_backend)) -> dict:
    """`protops structures export`: the stored structure file as text, `{"hid", "format", "content"}`
    (how a fold run's PDB leaves protops)."""
    try:
        row = get_by_handle(session, handle, expected="STR")
    except HandleError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    try:
        return {"hid": format_handle(row), "format": row.format, "content": storage.get(row.storage_uri).decode()}
    except StorageObjectNotFoundError:
        raise HTTPException(status_code=404, detail=f"{format_handle(row)}: the file is missing from storage") from None


@runners_router.get("/runners", response_model=TextReply, dependencies=[Depends(not_a_run_token)])
def list_runners(run: str | None = None, alive: bool = False, session: Session = Depends(get_session)):
    """`protops runners list [--run RUN-n] [--alive]`, as text."""
    return TextReply(text=reads.runners_text(session, find_run(session, run).id if run else None, alive))


@runners_router.get("/models", response_model=ModelsReply, dependencies=[Depends(not_a_run_token)])
def list_models(image_registry=Depends(get_image_registry)):
    """`protops models list` against the hub: the models in the registry its runners pull from (ECR, or the lab box's Docker). 502 when it can't be asked."""
    try:
        return ModelsReply(models=image_registry[0].models())
    except Unchecked as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@runners_router.get("/snapshot", dependencies=[Depends(not_a_run_token)])
def workloads_snapshot(session: Session = Depends(get_session)):
    """What the web UI's Workloads page shows: runners, hosts, GPUs, runs, read in a READ ONLY transaction."""
    return read_only_snapshot(session)


@router.post("/clear", dependencies=[Depends(not_a_run_token)])
def clear_finished_runs(session: Session = Depends(get_session)) -> dict:
    """The Workloads page's "Clear all finished": hide every finished run from it. Data and the CLI are untouched."""
    cleared = clear_runs(session)
    session.commit()
    return {"cleared": cleared}


@router.post("/{run}/clear", dependencies=[Depends(not_a_run_token)])
def clear_one_run(run: str, session: Session = Depends(get_session)) -> dict:
    """A finished run's "clear" button; 409 while the run is not finished."""
    try:
        cleared = clear_runs(session, find_run(session, run))
    except InvalidRunTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    session.commit()
    return {"cleared": cleared}


@router.post("/{run}/runner-token", response_model=TokenReply, dependencies=[Depends(not_a_run_token)])
def runner_token(run: str, session: Session = Depends(get_session), config: ApiAuthConfig = Depends(get_auth_config)):
    row = find_run(session, run)
    try:
        return TokenReply(token=mint(row.id, config), run_id=row.id, run_hid=row.hid, expires_in_s=config.ttl_s)
    except TokenError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
