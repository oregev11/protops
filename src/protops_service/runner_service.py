"""`RunnerService`: the server side of `RunnerPort`.

One service is bound to one run. Each method is **one transaction** that uses the same
`protops_db.workloads` calls, in the same order, a runner used to issue against Postgres itself,
so claims, leases and heartbeats keep their locking behaviour. It opens its own sessions from
`session_factory`, takes and returns the models of `protops_wire.dto`, and raises
`protops_wire.errors.PortError`s. The HTTP routers call it; so can a test or a dev run directly
(that is the in-process adapter, `local_port.LocalRunnerPort`).

This file holds the setup and liveness calls, the claim, close and hold calls
and the page, finish and report calls; the start calls follow later.

Example:
    >>> service = RunnerService(session_factory, run_id, storage)
    >>> service.register_runner(RegisterReq(runner_id=uuid4(), host_id=host.host_id, ...)).hid
    'RNR-1'
"""

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from protops_config.version import code_version
from protops_core.statuses import TERMINAL_RUN_STATUSES
from protops_db.models import Run, RunShard, RunnerClaim
from protops_db.models import Runner as RunnerRow
from protops_db.runs import RunNotFoundError, get_run
from protops_db.workloads import (
    claim_next_shard, claimable_count, db_now, finish_claim, free_gpus, gpu_holders, heartbeat, heartbeat_unless_lost,
    inheritable_gpus, lease_gpus, lock_owned_shard, record_error, register_host, register_runner, release_leases,
    release_shard, retry_shard, roll_up_run, set_runner_status, set_shard_status, shard_leases, update_shard_progress,
    fail_run,
)
from protops_db.workloads import restart_shard as reset_shard
from protops_db.runs import get_run_inputs, set_run_endpoint
from protops_job_maker.inputs import InputError, raw_items_from_manifest
from protops_job_maker.shards import in_shard
from protops_compute.image_registry import ImageRegistry
from protops_service.convert import claimed_shard, run_info, shard_state
from protops_service.pinning import ensure_model_image
from protops_service.page_writer import write_page
from protops_service.report import render_report, report_key
from protops_storage import StorageBackend
from protops_wire import MIN_PROTOCOL_VERSION, PROTOCOL_VERSION
from protops_wire.dto import (
    Beat, ClaimReply, CloseMode, CloseReply, FinishReq, GpuStatus, HoldReply, PageAck, PageReq, PrepareReply,
    PrepareReq, ProtocolInfo, RegisterReq, RunInfo, RunnerInfo, ShardState, StartedReq, StartFailedReq, StartInputs,
)
from protops_wire.errors import Conflict, NotFound

log = logging.getLogger(__name__)


def check_server(session_factory: Callable[[], Session], storage: StorageBackend | None) -> ProtocolInfo:
    """What `GET /api/v1/ping` answers: the DB answers, a probe object can be written to and removed from
    storage (when there is one), and which protocol versions this server speaks."""
    with session_factory() as session:
        session.execute(text("SELECT 1"))
    if storage is not None:
        uri = storage.put(f"reachability/api-{uuid.uuid4().hex[:8]}", b"ok", "text/plain")
        storage.delete(uri)
    return ProtocolInfo(protocol=PROTOCOL_VERSION, min_protocol=MIN_PROTOCOL_VERSION,
                        server_version=code_version() or "unknown")


class RunnerService:
    def __init__(self, session_factory: Callable[[], Session], run_id: uuid.UUID,
                 storage: StorageBackend | None = None, registry: ImageRegistry | None = None):
        self.session_factory, self.run_id, self.storage, self.registry = session_factory, run_id, storage, registry

    # ---- setup -----------------------------------------------------------------------

    def ping(self) -> ProtocolInfo:
        """The DB answers and, when this service has storage, a probe object can be written and removed."""
        return check_server(self.session_factory, self.storage)

    def get_run(self) -> RunInfo:
        with self.session_factory() as session:
            return run_info(self._run(session))

    def prepare(self, req: PrepareReq) -> PrepareReply:
        """Re-open a failed `--shard` and register the host in one transaction."""
        with self.session_factory() as session:
            run = self._run(session)
            if req.shard_index is not None:
                shard = next((s for s in run.shards if s.shard_index == req.shard_index), None)
                if shard is None:
                    raise NotFound(f"{run.hid} has no shard {req.shard_index} (it has {run.n_shards})")
                if shard.status == "failed":
                    retry_shard(session, run.id, req.shard_index)
            host = register_host(session, name=req.host_name, devices=req.devices, gpu_type=req.gpu_type,
                                 launcher=req.launcher, launch_ref=req.launch_ref,
                                 instance_type=req.instance_type, spot=req.spot, usd_per_hour=req.usd_per_hour)
            session.commit()
            return PrepareReply(host_id=host.id, run=run_info(run))

    def gpu_status(self, host_id: uuid.UUID) -> GpuStatus:
        """GPUs this run's runner could use on the host now (free, or a dead runner's of this run), and who holds the rest."""
        with self.session_factory() as session:
            usable = free_gpus(session, host_id) + inheritable_gpus(session, host_id, self.run_id)
            holders = gpu_holders(session, host_id)
            session.commit()   # `free_gpus` expires stale leases: a read that writes
            return GpuStatus(usable=usable, holders=holders)

    def register_runner(self, req: RegisterReq) -> RunnerInfo:
        """Add the runner; the same `runner_id` again (a retry after a lost response) returns the same runner."""
        with self.session_factory() as session:
            runner = session.get(RunnerRow, req.runner_id)
            if runner is None:
                self._run(session)
                runner = register_runner(
                    session, runner_id=req.runner_id, host_id=req.host_id, run_id=self.run_id,
                    parent_id=req.parent_id, started_by=req.started_by, git_sha=req.git_sha,
                    launcher=req.launcher, launch_ref=req.launch_ref, image=req.image)
                if req.launcher == "skypilot":   # the capacity came: the --spot-wait deadline no longer applies
                    self._run(session).spot_wait_until = None
                session.commit()
            elif runner.run_id != self.run_id:
                raise Conflict(f"runner {runner.hid} belongs to another run")
            return RunnerInfo(runner_id=runner.id, hid=runner.hid, host_id=runner.host_id)

    def claimable_count(self) -> int:
        with self.session_factory() as session:
            return claimable_count(session, run_id=self.run_id)

    # ---- liveness --------------------------------------------------------------------

    def heartbeat(self, runner_id: uuid.UUID, *, active_shards: int | None, shards_finished: int | None,
                  check_lost: bool) -> Beat:
        """Stamp the runner, its leases and host alive on the DB clock. With `check_lost`, a runner whose own
        beat is already stale is told so (`lost=True`) and is not revived."""
        with self.session_factory() as session:
            runner = self._runner(session, runner_id)
            if check_lost:
                beat = heartbeat_unless_lost(session, runner_id, active_shards=active_shards,
                                             shards_finished=shards_finished)
                if beat is None:
                    return Beat(status=runner.status, lost=True)
                runner = beat
            else:
                runner = heartbeat(session, runner_id, active_shards=active_shards, shards_finished=shards_finished)
            session.commit()
            return Beat(status=runner.status, lost=False)

    def runner_stopped(self, runner_id: uuid.UUID, *, exit_reason: str, last_error: str | None,
                       shards_finished: int, final_beat: bool) -> None:
        """Final counters (unless the claim was lost), then `stopped`: releases the runner's free leases."""
        with self.session_factory() as session:
            runner = self._runner(session, runner_id)
            if runner.status == "stopped":
                return
            if final_beat:
                heartbeat(session, runner_id, active_shards=0, shards_finished=shards_finished)
            set_runner_status(session, runner_id, "stopped", exit_reason=exit_reason, last_error=last_error)
            session.commit()

    def drain_children(self, parent_id: uuid.UUID) -> int:
        """A draining parent tells its running children to drain. Its own transaction, apart from the
        parent's heartbeat: both take the shared host row, in different orders (a deadlock otherwise)."""
        with self.session_factory() as session:
            self._runner(session, parent_id)
            drained = session.execute(update(RunnerRow).where(RunnerRow.parent_id == parent_id,
                                                              RunnerRow.status == "running")
                                      .values(status="draining")).rowcount
            session.commit()
            return drained

    def shard_error(self, runner_id: uuid.UUID, shard_id: uuid.UUID, message: str) -> None:
        """Note the error on the runner; a shard that never got past `queued` fails (and so does its run),
        because no one else will start it. A `running` shard is left: its model may live on and be taken over."""
        with self.session_factory() as session:
            runner = self._runner(session, runner_id)
            shard = session.get(RunShard, shard_id)
            if shard is None or shard.run_id != self.run_id:
                raise NotFound(f"no shard {shard_id} in this run")
            record_error(session, runner_id, f"{shard.hid}: {message}")
            if shard.status == "queued":
                set_shard_status(session, shard_id, "failed",
                                 error_summary=f"runner {runner.hid} could not drive it: {message}")
                roll_up_run(session, shard.run_id)
            session.commit()

    # ---- claims ----------------------------------------------------------------------

    def claim(self, runner_id: uuid.UUID, *, shard_index: int | None, gpus_per_shard: int) -> ClaimReply:
        """Lease the GPUs a shard needs and claim the run's next free shard with them, in one transaction. With
        too few free GPUs a dead runner's shard whose GPUs are on this host can still be taken over. Repeating the
        call (a response was lost) returns the shard this runner already holds, never a second one."""
        with self.session_factory() as session:
            runner = self._runner(session, runner_id)
            held = session.scalars(
                select(RunShard).join(RunnerClaim, RunnerClaim.shard_id == RunShard.id)
                .where(RunnerClaim.runner_id == runner_id, RunnerClaim.outcome.is_(None),
                       RunShard.runner_id == runner_id, RunShard.status.not_in(TERMINAL_RUN_STATUSES))
            ).first()
            if held is not None:
                return ClaimReply(kind="claimed", claim=claimed_shard(session, held))
            run = self._run(session)
            if self.registry is not None and not run.model_image_pinned:   # a runner started by hand: pin its model now
                ensure_model_image(session, run, self.registry)
            leases = lease_gpus(session, runner.host_id, runner_id, n=gpus_per_shard)
            shard = claim_next_shard(session, runner_id, shard_index=shard_index,
                                     lease_ids=[lease.id for lease in leases or []], takeover_only=leases is None)
            if shard is None:
                left = claimable_count(session, run_id=self.run_id)
                session.rollback()   # the leases were never committed: the GPUs stay free
                return ClaimReply(kind="busy" if leases is None and left else "nothing")
            claim = claimed_shard(session, shard)
            session.commit()
            return ClaimReply(kind="claimed", claim=claim)

    def shard_state(self, shard_id: uuid.UUID) -> ShardState:
        with self.session_factory() as session:
            shard = self._shard(session, shard_id)
            return shard_state(shard, self._run(session))

    def close_shard(self, runner_id: uuid.UUID, shard_id: uuid.UUID, mode: CloseMode, *,
                    keep_gpus: bool) -> CloseReply:
        """End this runner's claim. `finished`: close it and free the GPUs unless `keep_gpus` (a held model keeps
        its GPU). `handed_back` (drain): release the shard, the GPUs stay with it since its model still runs.
        `lost`: the runner stopped its model; release the shard and GPUs, unless another runner owns the shard now."""
        with self.session_factory() as session:
            self._runner(session, runner_id)
            shard = self._shard(session, shard_id)
            owned = True
            if mode == "finished":
                finish_claim(session, runner_id, shard_id)
                if not keep_gpus:
                    release_leases(session, shard_leases(session, shard_id))
            elif mode == "lost":
                owned = shard.runner_id == runner_id
                if owned:
                    release_shard(session, runner_id, shard_id)
                    release_leases(session, shard_leases(session, shard_id))
            else:
                release_shard(session, runner_id, shard_id)
            session.commit()
            return CloseReply(owned=owned)

    # ---- holding a failed shard's model for inspection -------------------------------

    def begin_hold(self, runner_id: uuid.UUID, shard_id: uuid.UUID, seconds: float) -> HoldReply:
        with self.session_factory() as session:
            runner = self._runner(session, runner_id)
            shard = self._shard(session, shard_id)
            runner.holding_until = until = db_now(session) + timedelta(seconds=seconds)
            reply = HoldReply(until=until, run_hid=self._run(session).hid, shard_index=shard.shard_index)
            session.commit()
            return reply

    def hold_status(self, runner_id: uuid.UUID) -> bool:
        """True while `holding_until` is in the future on the DB clock (`run cancel` clears it)."""
        with self.session_factory() as session:
            until = self._runner(session, runner_id).holding_until
            return until is not None and until > db_now(session)

    def end_hold(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> None:
        """Clear the hold, then free the shard's GPUs: the runner row first, then its leases (the heartbeat
        takes them in this order too; the other order can deadlock)."""
        with self.session_factory() as session:
            runner = self._runner(session, runner_id)
            runner.holding_until = None
            session.flush()
            release_leases(session, shard_leases(session, shard_id))
            session.commit()

    # ---- starting a shard ------------------------------------------------------------

    def start_inputs(self, shard_id: uuid.UUID) -> StartInputs:
        """The shard's raw items for bleaching. `Conflict` unless the shard is `queued`."""
        storage = self._need_storage()
        with self.session_factory() as session:
            shard, run = self._shard(session, shard_id), self._run(session)
            if shard.status != "queued":
                raise Conflict(f"{shard.hid} is {shard.status}, not queued")
            manifest = [e for e in get_run_inputs(session, run.id).values()
                        if in_shard(e.item_id, shard.item_from, shard.item_to)]
            try:
                items, structures = raw_items_from_manifest(session, storage, manifest)
            except InputError as exc:
                raise Conflict(str(exc)) from None
            return StartInputs(run=run_info(run), items=items, structures=structures, had_inputs=bool(manifest))

    def started(self, shard_id: uuid.UUID, req: StartedReq) -> ShardState:
        """The model is up (or every item was skipped): record where and what bleaching did, mark the shard
        `running` (or `succeeded` with nothing to send), roll the run up. A repeat changes nothing."""
        with self.session_factory() as session:
            self._runner(session, req.runner_id)
            shard, run = self._shard(session, shard_id), self._run(session)
            if shard.status == "queued":
                _record_bleaching(run, shard, {"name": req.model_name, "version": req.model_version},
                                  req.recipe, req.prep)
                if req.nothing_to_send:
                    set_shard_status(session, shard_id, "succeeded")
                else:
                    shard.model_endpoint = req.endpoint
                    if run.model_image:  # an image run records where its model came up; an endpoint run keeps its URL
                        set_run_endpoint(session, run.id, req.endpoint)
                    set_shard_status(session, shard_id, "running")
                roll_up_run(session, run.id)
                session.commit()
            return shard_state(session.get(RunShard, shard_id), self._run(session))

    def start_failed(self, shard_id: uuid.UUID, req: StartFailedReq) -> None:
        """Fail the shard (and so its run); with `run_wide`, fail the whole run, since every shard would hit it.
        Bleaching notes recorded before the failure are kept."""
        with self.session_factory() as session:
            self._runner(session, req.runner_id)
            shard, run = self._shard(session, shard_id), self._run(session)
            if shard.status in TERMINAL_RUN_STATUSES:
                return
            if req.prep is not None:
                _record_bleaching(run, shard, {}, req.prep.get("recipe") or [], req.prep)
            set_shard_status(session, shard_id, "failed", error_summary=req.summary)
            if req.run_wide:
                fail_run(session, run.id, f"{shard.hid}: {req.summary}")
            else:
                roll_up_run(session, run.id)   # the run fails too, its error naming the shard
            session.commit()

    def restart_shard(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> ShardState:
        """A taken-over shard with no model to adopt: delete its partial output and queue it again."""
        with self.session_factory() as session:
            self._runner(session, runner_id)
            shard = self._shard(session, shard_id)
            reset_shard(session, shard_id)
            roll_up_run(session, shard.run_id)
            session.commit()
            return shard_state(session.get(RunShard, shard_id), self._run(session))

    def mark_cancelled(self, runner_id: uuid.UUID, shard_id: uuid.UUID) -> ShardState:
        """A taken-over shard that was `cancelling`: finish the cancel."""
        with self.session_factory() as session:
            self._runner(session, runner_id)
            shard = self._shard(session, shard_id)
            set_shard_status(session, shard_id, "cancelled")
            roll_up_run(session, shard.run_id)
            session.commit()
            return shard_state(session.get(RunShard, shard_id), self._run(session))

    def set_model_log(self, shard_id: uuid.UUID, uri: str) -> None:
        """Remember where the shard's model log lives."""
        with self.session_factory() as session:
            self._shard(session, shard_id).model_log_uri = uri
            session.commit()

    # ---- driving a shard -------------------------------------------------------------

    def accept_page(self, shard_id: uuid.UUID, req: PageReq) -> PageAck:
        """Write one result page exactly once, in one transaction: lock the shard and check the runner still owns
        it, compare-and-set on the cursor, write the rows and files, advance progress, roll the run up and render
        its report. `lost`: not this runner's any more, nothing written. `duplicate`: this page was already applied
        (a retry after a lost response), nothing written again. A cursor that matches neither is a `Conflict`."""
        storage = self._need_storage()
        with self.session_factory() as session:
            self._runner(session, req.runner_id)
            shard = self._shard(session, shard_id)
            run = self._run(session)
            if not lock_owned_shard(session, shard_id, req.runner_id):
                return self._ack("lost", shard, run)
            session.refresh(shard)   # the lock was taken just now: read the row as it is
            current = shard.result_cursor or "0"
            if req.from_cursor != current:
                if shard.result_cursor is not None and shard.result_cursor == req.next_cursor:
                    return self._ack("duplicate", shard, run)
                raise Conflict(f"{shard.hid} is at cursor {current!r}; this page was fetched from {req.from_cursor!r}")
            write = write_page(session, storage, run.id, req.items)
            try:   # anything from here on failing must not leave the files `write_page` stored behind
                update_shard_progress(
                    session, shard.id, processed_count=shard.processed_count + len(req.items),
                    result_cursor=req.next_cursor, produced_count=req.produced_count,
                    total_expected=req.total_expected)
                if req.done:
                    set_shard_status(session, shard.id, "succeeded")
                roll_up_run(session, run.id)
                self._publish_report(session, run, req.log_uri)   # with `succeeded`, in the same transaction
                session.commit()
            except Exception:
                session.rollback()
                for uri in write.stored_uris:
                    storage.delete(uri)
                raise
            return self._ack("applied", shard, run, written=len(req.items), problems=write.problems)

    def finish_shard(self, shard_id: uuid.UUID, req: FinishReq) -> ShardState:
        """End a shard's driving. `succeeded` was already recorded with its last page; `failed` / `cancelled` set
        the shard's status and roll the run up (unless the shard is already terminal); `released` changes no
        status (another runner resumes it); `crashed` fails the shard first and in its own transaction, so a
        run never stays `running` even when the report or log cannot be written."""
        self._need_storage()
        with self.session_factory() as session:
            self._runner(session, req.runner_id)
            shard = self._shard(session, shard_id)
            run = self._run(session)
            if req.mode in ("failed", "cancelled", "crashed") and shard.status not in TERMINAL_RUN_STATUSES:
                failed = req.mode != "cancelled"
                set_shard_status(session, shard_id, "failed" if failed else "cancelled",
                                 error_summary=req.message if failed else None)
                roll_up_run(session, run.id)
                if req.mode == "crashed":
                    session.commit()   # the status is safe now; the report is best effort
            try:
                self._publish_report(session, run, req.log_uri)
                session.commit()
            except Exception:
                if req.mode != "crashed":
                    raise
                log.exception("%s: could not publish the report of a crashed shard", shard.hid)
                session.rollback()
            return shard_state(session.get(RunShard, shard_id), self._run(session))

    def refresh_report(self, log_uri: str | None) -> None:
        """Re-render the run's report (and remember the log) without changing any status."""
        self._need_storage()
        with self.session_factory() as session:
            self._publish_report(session, self._run(session), log_uri)
            session.commit()

    # ---- helpers ---------------------------------------------------------------------

    def _need_storage(self) -> StorageBackend:
        if self.storage is None:
            raise RuntimeError("this RunnerService has no storage: it cannot write result files or reports")
        return self.storage

    def _publish_report(self, session: Session, run: Run, log_uri: str | None) -> None:
        """Remember where the run log is (the first time), then render the report to its one fixed key."""
        if run.log_uri is None and log_uri is not None:
            run.log_uri = log_uri
        log_url = self.storage.url_for(run.log_uri) if run.log_uri else None
        report_uri = self.storage.put(
            report_key(run), render_report(run, datetime.now(timezone.utc), log_url).encode(), "text/html")
        if run.report_uri is None:
            run.report_uri = report_uri

    @staticmethod
    def _ack(status: str, shard: RunShard, run: Run, *, written: int = 0, problems: list[str] | None = None) -> PageAck:
        return PageAck(status=status, written=written, problems=problems or [], shard_status=shard.status,
                       run_status=run.status, processed_count=shard.processed_count,
                       run_produced_count=run.produced_count)

    def _shard(self, session: Session, shard_id: uuid.UUID) -> RunShard:
        shard = session.get(RunShard, shard_id)
        if shard is None or shard.run_id != self.run_id:
            raise NotFound(f"no shard {shard_id} in this run")
        return shard

    def _run(self, session: Session) -> Run:
        try:
            return get_run(session, self.run_id)
        except RunNotFoundError as exc:
            raise NotFound(str(exc)) from None

    def _runner(self, session: Session, runner_id: uuid.UUID) -> RunnerRow:
        runner = session.get(RunnerRow, runner_id)
        if runner is None or runner.run_id != self.run_id:
            raise NotFound(f"no runner {runner_id} in this run")
        return runner


def _record_bleaching(run: Run, shard: RunShard, metadata: dict, recipe: list[dict], prep: dict | None) -> None:
    """What this shard's bleaching did goes on the shard; the first shard to start also records the
    effective recipe, and the model's own name and version, on the run.
    Two shards starting at once may both write them: harmless, the pin means they write the same values."""
    shard.prep = None if prep is None else {"notes": prep["notes"], "skipped": prep["skipped"], "sent": prep["sent"]}
    if (run.prep or {}).get("recipe") is None:
        run.prep = {**(run.prep or {}), "recipe": recipe}
        run.model_name, run.model_version = metadata.get("name") or run.model_name, metadata.get("version") or run.model_version
