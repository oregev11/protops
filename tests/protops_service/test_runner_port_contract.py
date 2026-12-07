"""The server side of `RunnerPort`, setup and liveness.

One contract suite: its `port` fixture is parametrized, so the HTTP adapter runs the very
same tests. Real Postgres with real commits, as the runner itself uses (the `world` fixture of the
runner tests creates and cleans the rows).
"""

import inspect
import uuid
from pathlib import Path
from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from protops_db.models import Run, RunShard, Runner as RunnerRow
from protops_db.workloads import set_shard_status
from protops_config.config import ApiAuthConfig
from protops_service.local_port import LocalRunnerPort
from protops_service.tokens import mint
from protops_wire import PROTOCOL_VERSION, RunnerPort
from protops_wire.client import ApiClient
from protops_wire.http_port import HttpRunnerPort
from protops_wire.dto import PrepareReq, RegisterReq
from protops_wire.errors import Conflict, NotFound

from tests.protops_runner.test_runner import queue, world  # noqa: F401  (world is a fixture)
from tests.support.live_api import LiveServer, runner_app

pytestmark = pytest.mark.integration

TOKENS = ApiAuthConfig(secrets=("contract-secret",))

PORT_METHODS = {name for name, _ in inspect.getmembers(RunnerPort, inspect.isfunction) if not name.startswith("_")}


class Remote:
    """A port reached over HTTP, with the server-side service's test handles (`session_factory`, `world`,
    `run_id_`, `storage`) so the tests can look at the DB and swap storage behind the API."""

    def __init__(self, http_port, service):
        object.__setattr__(self, "_http", http_port)
        object.__setattr__(self, "_service", service)

    def __getattr__(self, name):
        return getattr(self._http if name in PORT_METHODS else self._service, name)

    def __setattr__(self, name, value):
        setattr(self._service, name, value)


def make_port(request, world, run_id):  # noqa: F811
    service = LocalRunnerPort(world.factory, run_id, world.storage)
    service.world, service.run_id_ = world, run_id
    if request.param == "local":
        return service
    server = LiveServer(runner_app(world.factory, lambda: service.storage, TOKENS)).start()
    request.addfinalizer(server.stop)
    return Remote(HttpRunnerPort(ApiClient(server.url, mint(run_id, TOKENS))), service)


@pytest.fixture(params=["local", "http"])
def port(request, world):  # noqa: F811
    """A port bound to a fresh queued run with two shards: in-process, and over HTTP to a real server."""
    return make_port(request, world, queue(world, shards=2))


def prepare(port, shard_index=None, devices=("0", "1")):
    return port.prepare(PrepareReq(shard_index=shard_index, host_name=f"{port.world.tag}-host", devices=list(devices),
                                   gpu_type="A10G", launcher="local", launch_ref=None))


def register(port, host_id, parent_id=None, runner_id=None):
    return port.register_runner(RegisterReq(runner_id=runner_id or uuid.uuid4(), host_id=host_id, parent_id=parent_id,
                                            started_by="alice", git_sha="abc", launcher="local", launch_ref=None))


def row(port, model, id_):
    with port.world.factory() as session:
        session.expunge_all()
        found = session.get(model, id_)
        session.expunge(found) if found is not None else None
        return found


def test_every_method_the_service_has_so_far_matches_the_port_signature(port):
    """The slices land one by one; until the last, check what exists. Then `isinstance` will do."""
    own = {name for name in dir(type(port)) if not name.startswith("_") and callable(getattr(type(port), name))}
    for name in own:
        assert name in PORT_METHODS, f"{name} is not on RunnerPort"
        theirs = list(inspect.signature(getattr(RunnerPort, name)).parameters)
        assert list(inspect.signature(getattr(type(port), name)).parameters) == theirs, name


def test_ping_reports_the_protocol_and_leaves_no_probe_behind(port):
    info = port.ping()
    assert info.protocol == PROTOCOL_VERSION and info.min_protocol <= info.protocol
    probes = list((port.world.storage._root / "reachability").glob("*"))
    assert probes == []   # written and removed


def test_get_run_describes_the_run_and_its_shards_in_order(port):
    run = port.get_run()
    assert run.hid.startswith("RUN-") and run.task == "score" and run.n_shards == 2
    assert [s.shard_index for s in run.shards] == [0, 1] and {s.status for s in run.shards} == {"queued"}


def test_a_run_that_is_not_there_is_not_found(world):  # noqa: F811
    with pytest.raises(NotFound):
        LocalRunnerPort(world.factory, uuid.uuid4()).get_run()


def test_preparing_twice_shares_one_host_and_refreshes_its_gpus(port):
    first = prepare(port, devices=("0",))
    second = prepare(port, devices=("0", "1"))
    assert first.host_id == second.host_id and first.run.id == port.run_id_
    assert port.gpu_status(first.host_id).usable == 2


def test_preparing_with_a_failed_shard_reopens_it_and_a_missing_shard_is_not_found(port):
    with port.session_factory() as session:
        shard = session.scalars(select(RunShard).where(RunShard.run_id == port.run_id_,
                                                       RunShard.shard_index == 1)).one()
        set_shard_status(session, shard.id, "failed", error_summary="boom")
        session.execute(update(Run).where(Run.id == port.run_id_).values(status="failed"))
        session.commit()

    prepared = prepare(port, shard_index=1)
    assert {s.shard_index: s.status for s in prepared.run.shards}[1] == "queued"
    with pytest.raises(NotFound):
        prepare(port, shard_index=9)


def test_registering_the_same_runner_id_again_returns_the_same_runner(port):
    host = prepare(port).host_id
    runner_id = uuid.uuid4()
    first, again = register(port, host, runner_id=runner_id), register(port, host, runner_id=runner_id)
    assert first == again and first.hid.startswith("RNR-")


def test_a_runner_of_another_run_cannot_be_registered_here(port, world):  # noqa: F811
    host = prepare(port).host_id
    other = LocalRunnerPort(world.factory, queue(world))
    runner_id = uuid.uuid4()
    register(other, host, runner_id=runner_id)
    with pytest.raises(Conflict):
        register(port, host, runner_id=runner_id)


def test_claimable_count_is_the_runs_unclaimed_shards(port):
    assert port.claimable_count() == 2


def test_a_heartbeat_keeps_the_runner_alive_and_shows_a_drain_set_elsewhere(port):
    runner = register(port, prepare(port).host_id)
    assert port.heartbeat(runner.runner_id, active_shards=1, shards_finished=0, check_lost=True).status == "running"

    with port.session_factory() as session:
        session.execute(update(RunnerRow).where(RunnerRow.id == runner.runner_id).values(status="draining"))
        session.commit()
    beat = port.heartbeat(runner.runner_id, active_shards=None, shards_finished=None, check_lost=False)
    assert beat.status == "draining" and not beat.lost
    assert row(port, RunnerRow, runner.runner_id).active_shards == 1   # None leaves a counter alone


def test_a_runner_that_slept_past_the_deadline_is_told_it_is_lost_and_is_not_revived(port):
    runner = register(port, prepare(port).host_id)
    with port.session_factory() as session:
        session.execute(update(RunnerRow).where(RunnerRow.id == runner.runner_id)
                        .values(heartbeat_at=func.now() - timedelta(minutes=5)))
        session.commit()
    stale_at = row(port, RunnerRow, runner.runner_id).heartbeat_at

    beat = port.heartbeat(runner.runner_id, active_shards=0, shards_finished=0, check_lost=True)
    assert beat.lost
    assert row(port, RunnerRow, runner.runner_id).heartbeat_at == stale_at


def test_a_heartbeat_for_an_unknown_runner_is_not_found(port):
    with pytest.raises(NotFound):
        port.heartbeat(uuid.uuid4(), active_shards=0, shards_finished=0, check_lost=True)


def test_stopping_records_the_reason_and_counters_and_repeating_it_changes_nothing(port):
    runner = register(port, prepare(port).host_id)
    port.runner_stopped(runner.runner_id, exit_reason="done", last_error=None, shards_finished=3, final_beat=True)
    stopped = row(port, RunnerRow, runner.runner_id)
    assert stopped.status == "stopped" and stopped.exit_reason == "done" and stopped.shards_finished == 3

    port.runner_stopped(runner.runner_id, exit_reason="crashed", last_error="x", shards_finished=9, final_beat=True)
    again = row(port, RunnerRow, runner.runner_id)
    assert again.exit_reason == "done" and again.stopped_at == stopped.stopped_at


def test_a_lost_runner_stops_without_a_last_beat(port):
    runner = register(port, prepare(port).host_id)
    before = row(port, RunnerRow, runner.runner_id).heartbeat_at
    port.runner_stopped(runner.runner_id, exit_reason="lost_claim", last_error=None, shards_finished=0, final_beat=False)
    assert row(port, RunnerRow, runner.runner_id).heartbeat_at == before


def test_a_parent_drains_its_running_children_only(port):
    host = prepare(port).host_id
    parent = register(port, host)
    kids = [register(port, host, parent_id=parent.runner_id) for _ in range(2)]
    port.runner_stopped(kids[1].runner_id, exit_reason="done", last_error=None, shards_finished=0, final_beat=False)

    assert port.drain_children(parent.runner_id) == 1
    assert row(port, RunnerRow, kids[0].runner_id).status == "draining"
    assert row(port, RunnerRow, kids[1].runner_id).status == "stopped"


def test_a_shard_error_fails_a_queued_shard_but_not_a_running_one(port):
    runner = register(port, prepare(port).host_id)
    shards = port.get_run().shards
    with port.session_factory() as session:
        set_shard_status(session, shards[1].id, "running")
        session.commit()

    port.shard_error(runner.runner_id, shards[0].id, "no such image")
    port.shard_error(runner.runner_id, shards[1].id, "poll exploded")

    assert row(port, RunShard, shards[0].id).status == "failed"
    assert "no such image" in row(port, RunShard, shards[0].id).error_summary
    assert row(port, RunShard, shards[1].id).status == "running"
    assert row(port, Run, port.run_id_).status == "running"   # the run follows its shards: it fails once all are done
    assert row(port, RunnerRow, runner.runner_id).last_error.endswith("poll exploded")


def test_gpu_status_names_the_holders(port):
    host = prepare(port).host_id
    status = port.gpu_status(host)
    assert status.usable == 2 and status.holders == "none"


# ---- claims, closing, holding ----------------------------------------------------------


def claim(port, runner, gpus=1, shard_index=None):
    return port.claim(runner.runner_id, shard_index=shard_index, gpus_per_shard=gpus)


def runner_on(port, devices=("0", "1")):
    return register(port, prepare(port, devices=devices).host_id)


def test_a_claim_takes_the_next_shard_and_leases_a_gpu_for_it(port):
    runner = runner_on(port)
    reply = claim(port, runner)
    assert reply.kind == "claimed" and reply.claim.shard_index == 0 and reply.claim.devices == ["0"]
    assert reply.claim.run.hid == port.get_run().hid and reply.claim.status == "queued"
    assert port.gpu_status(runner.host_id).usable == 1


def test_a_cpu_run_claims_a_shard_without_a_gpu(port):
    runner = runner_on(port, devices=())
    assert claim(port, runner, gpus=0).claim.devices == []


def test_repeating_a_claim_returns_the_shard_already_held_not_a_second_one(port):
    runner = runner_on(port)
    first, again = claim(port, runner), claim(port, runner)
    assert again.kind == "claimed" and again.claim.id == first.claim.id and again.claim.devices == ["0"]
    assert port.claimable_count() == 1 and port.gpu_status(runner.host_id).usable == 1   # nothing extra was taken


def test_a_second_runner_gets_the_other_shard_and_the_other_gpu(port):
    host = prepare(port).host_id
    a, b = register(port, host), register(port, host)
    first, second = claim(port, a), claim(port, b)
    assert {first.claim.shard_index, second.claim.shard_index} == {0, 1}
    assert sorted(first.claim.devices + second.claim.devices) == ["0", "1"]
    assert claim(port, a, gpus=0).kind == "claimed"   # a runner with a claim replays it, even asking for no GPU
    assert port.claimable_count() == 0


def test_without_a_free_gpu_the_answer_is_busy_when_shards_are_left_and_nothing_when_none_are(port):
    host = prepare(port, devices=("0",)).host_id
    a, b = register(port, host), register(port, host)
    claim(port, a)
    assert claim(port, b).kind == "busy"          # shard 1 is free but GPU0 is leased
    close = port.close_shard(a.runner_id, claim(port, a).claim.id, "finished", keep_gpus=False)
    assert close.owned
    one = claim(port, b)                           # now GPU0 is free again
    assert one.kind == "claimed" and one.claim.shard_index == 1


def test_two_runners_claiming_at_once_never_get_the_same_shard(port):
    import threading

    host = prepare(port).host_id
    runners = [register(port, host) for _ in range(2)]
    got, errors, barrier = [], [], threading.Barrier(2)

    def go(runner):
        barrier.wait()
        try:
            got.append(claim(port, runner).claim)
        except BaseException as exc:   # a skip or a failure in a thread would vanish: hand it to the test
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(r,)) for r in runners]
    [t.start() for t in threads]
    [t.join() for t in threads]
    if errors:
        raise errors[0]
    assert len({c.id for c in got}) == 2 and sorted(d for c in got for d in c.devices) == ["0", "1"]


def test_shard_state_reports_owner_status_and_the_runs_status(port):
    runner = runner_on(port)
    shard = claim(port, runner).claim
    state = port.shard_state(shard.id)
    assert state.owner_runner_id == runner.runner_id and state.shard_status == "queued"
    assert state.run_status == "queued" and state.result_cursor is None and state.run_produced_count == 0
    with pytest.raises(NotFound):
        port.shard_state(uuid.uuid4())


def test_finishing_a_shard_gives_its_gpu_back_unless_the_model_is_held(port):
    runner = runner_on(port, devices=("0",))
    shard = claim(port, runner).claim
    assert port.close_shard(runner.runner_id, shard.id, "finished", keep_gpus=True).owned
    assert port.gpu_status(runner.host_id).usable == 0               # held: the model still sits on GPU0
    port.end_hold(runner.runner_id, shard.id)
    assert port.gpu_status(runner.host_id).usable == 1


def test_a_handed_back_shard_keeps_its_gpu_and_another_runner_takes_it_over(port):
    host = prepare(port, devices=("0",)).host_id
    a, b = register(port, host), register(port, host)
    shard = claim(port, a).claim
    port.close_shard(a.runner_id, shard.id, "handed_back", keep_gpus=True)
    assert port.shard_state(shard.id).owner_runner_id is None
    assert port.gpu_status(host).usable == 1       # inheritable: the shard's own GPU comes with it

    taken = claim(port, b)
    assert taken.kind == "claimed" and taken.claim.id == shard.id and taken.claim.devices == ["0"]


def test_a_lost_runner_releases_only_a_shard_it_still_owns(port):
    host = prepare(port, devices=("0",)).host_id
    a, b = register(port, host), register(port, host)
    shard = claim(port, a).claim
    port.close_shard(a.runner_id, shard.id, "handed_back", keep_gpus=True)
    claim(port, b)                                  # b took it over
    assert port.close_shard(a.runner_id, shard.id, "lost", keep_gpus=False).owned is False
    assert port.shard_state(shard.id).owner_runner_id == b.runner_id

    assert port.close_shard(b.runner_id, shard.id, "lost", keep_gpus=False).owned is True
    assert port.shard_state(shard.id).owner_runner_id is None


def test_a_hold_lasts_until_it_runs_out_or_is_cleared_and_ending_it_frees_the_gpu(port):
    runner = runner_on(port, devices=("0",))
    shard = claim(port, runner).claim
    port.close_shard(runner.runner_id, shard.id, "finished", keep_gpus=True)

    hold = port.begin_hold(runner.runner_id, shard.id, 60)
    assert hold.shard_index == shard.shard_index and hold.run_hid == shard.run.hid
    assert port.hold_status(runner.runner_id) is True

    with port.session_factory() as session:         # `protops run cancel` clears it
        session.execute(update(RunnerRow).where(RunnerRow.id == runner.runner_id).values(holding_until=None))
        session.commit()
    assert port.hold_status(runner.runner_id) is False

    port.end_hold(runner.runner_id, shard.id)
    assert port.gpu_status(runner.host_id).usable == 1


def test_a_hold_that_has_run_out_is_over(port):
    runner = runner_on(port)
    shard = claim(port, runner).claim
    port.begin_hold(runner.runner_id, shard.id, 0.05)
    import time

    time.sleep(0.2)
    assert port.hold_status(runner.runner_id) is False


# ---- pages, finishing, the report -----------------------------------------------------

from protops_core import ScoreValue, SequenceRecord  # noqa: E402
from protops_db.models import Score, Structure  # noqa: E402
from protops_wire.dto import FinishReq, PageReq  # noqa: E402


def owned_shard(port):
    """A runner that owns shard 0, started (`running`) as `started` would leave it."""
    runner = runner_on(port, devices=())
    shard = claim(port, runner, gpus=0).claim
    with port.session_factory() as session:
        set_shard_status(session, shard.id, "running")
        session.commit()
    return runner, shard


def page_of(runner, shard, from_cursor="0", next_cursor="1", item="1", done=False, log_uri="runs/log.txt"):
    return PageReq(runner_id=runner.runner_id, from_cursor=from_cursor, next_cursor=next_cursor, done=done,
                   items=[SequenceRecord(item_id=item, scores=[ScoreValue("length", 8.0)])],
                   produced_count=int(next_cursor), total_expected=2, log_uri=log_uri)


def score_count(port):
    with port.session_factory() as session:
        return session.scalar(select(func.count()).select_from(Score).where(Score.run_id == port.run_id_))


def test_a_page_is_written_once_and_moves_the_cursor_progress_and_report(port):
    runner, shard = owned_shard(port)
    ack = port.accept_page(shard.id, page_of(runner, shard))

    assert ack.status == "applied" and ack.written == 1 and ack.processed_count == 1
    state = port.shard_state(shard.id)
    assert state.result_cursor == "1" and state.processed_count == 1 and score_count(port) == 1
    run = row(port, Run, port.run_id_)
    assert run.report_uri and run.log_uri == "runs/log.txt"


def test_the_same_page_sent_again_is_acknowledged_and_not_written_again(port):
    runner, shard = owned_shard(port)
    request = page_of(runner, shard)
    port.accept_page(shard.id, request)

    again = port.accept_page(shard.id, request)
    assert again.status == "duplicate" and again.written == 0
    assert score_count(port) == 1 and port.shard_state(shard.id).processed_count == 1


def test_a_page_from_a_cursor_the_shard_has_moved_past_is_a_conflict(port):
    runner, shard = owned_shard(port)
    port.accept_page(shard.id, page_of(runner, shard, "0", "1"))
    port.accept_page(shard.id, page_of(runner, shard, "1", "2", item="2"))
    with pytest.raises(Conflict):
        port.accept_page(shard.id, page_of(runner, shard, "0", "1"))
    assert score_count(port) == 2


def test_a_runner_that_does_not_own_the_shard_is_told_lost_and_writes_nothing(port):
    runner, shard = owned_shard(port)
    heir = register(port, prepare(port).host_id)
    port.close_shard(runner.runner_id, shard.id, "handed_back", keep_gpus=False)
    claim(port, heir, gpus=0)
    ack = port.accept_page(shard.id, page_of(runner, shard))
    assert ack.status == "lost" and score_count(port) == 0 and port.shard_state(shard.id).result_cursor is None


@pytest.fixture(params=["local", "http"])
def single(request, world):  # noqa: F811
    """A port bound to a fresh queued run with ONE shard, so the run follows that shard."""
    return make_port(request, world, queue(world, shards=1))


def test_the_last_page_commits_succeeded_with_the_report_in_the_same_transaction(single):
    """Regression (an e2e flake): `succeeded` must never be visible before the report exists."""
    runner, shard = owned_shard(single)
    ack = single.accept_page(shard.id, page_of(runner, shard, done=True))

    assert (ack.shard_status, ack.run_status) == ("succeeded", "succeeded")
    run = row(single, Run, single.run_id_)
    assert run.status == "succeeded" and run.report_uri and run.log_uri == "runs/log.txt"
    assert "succeeded" in single.world.storage.get(run.report_uri).decode()


PDB = (Path(__file__).parents[1] / "protops_catalog/fixtures/pdb_1CRN.pdb").read_text()


def stored_structures(port):
    return [p for p in (port.world.storage._root).rglob("*") if p.is_file() and p.suffix == ".pdb"]


@pytest.mark.parametrize("failing", ["commit", "roll_up"])
def test_a_page_that_fails_after_its_files_were_stored_deletes_them_and_writes_nothing(port, monkeypatch, failing):
    """The structure files are written before the transaction ends; if it fails they must not stay behind."""
    import protops_service.runner_service as service_module

    runner, shard = owned_shard(port)
    record = SequenceRecord(item_id=None, parent_id="1", sequence="TTCC", structure=PDB, structure_format="pdb")
    request = PageReq(runner_id=runner.runner_id, from_cursor="0", next_cursor="1", done=False, items=[record],
                      produced_count=1, total_expected=2, log_uri=None)

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    if failing == "commit":
        monkeypatch.setattr(Session, "commit", boom)
    else:
        monkeypatch.setattr(service_module, "roll_up_run", boom)
    with pytest.raises(RuntimeError, match="disk full"):
        port.accept_page(shard.id, request)
    monkeypatch.undo()

    assert stored_structures(port) == []
    assert score_count(port) == 0 and port.shard_state(shard.id).result_cursor is None
    with port.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Structure).where(Structure.run_id == port.run_id_)) == 0


def test_finishing_failed_sets_the_shard_and_the_run_error_and_a_repeat_changes_nothing(port):
    runner, shard = owned_shard(port)
    state = port.finish_shard(shard.id, FinishReq(runner_id=runner.runner_id, mode="failed",
                                                  message="model container unreachable", log_uri="runs/log.txt"))
    assert state.shard_status == "failed"
    assert "model container unreachable" in row(port, RunShard, shard.id).error_summary

    again = port.finish_shard(shard.id, FinishReq(runner_id=runner.runner_id, mode="failed", message="x", log_uri=None))
    assert again.shard_status == "failed"   # a repeat changes nothing


def test_a_cancelled_shard_is_ended_and_the_one_shard_run_with_it(single):
    runner, shard = owned_shard(single)
    with single.session_factory() as session:   # `protops run cancel` asks first
        set_shard_status(session, shard.id, "cancelling")
        session.commit()
    state = single.finish_shard(shard.id, FinishReq(runner_id=runner.runner_id, mode="cancelled",
                                                    message="cancelled by user", log_uri="runs/log.txt"))
    assert state.shard_status == "cancelled" and state.run_status == "cancelled"
    assert row(single, Run, single.run_id_).error_summary is None


def test_releasing_changes_no_status_but_refreshes_the_report(port):
    runner, shard = owned_shard(port)
    state = port.finish_shard(shard.id, FinishReq(runner_id=runner.runner_id, mode="released", message="handed back",
                                                  log_uri="runs/log.txt"))
    assert state.shard_status == "running" and row(port, Run, port.run_id_).report_uri


def test_a_crash_fails_the_shard_even_when_the_report_cannot_be_written(port):
    runner, shard = owned_shard(port)

    class Broken:
        def put(self, *a, **k):
            raise PermissionError("denied")

        def url_for(self, uri):
            return uri

    port.storage = Broken()
    state = port.finish_shard(shard.id, FinishReq(runner_id=runner.runner_id, mode="crashed",
                                                  message="orchestrator crashed: boom", log_uri=None))
    assert state.shard_status == "failed"
    assert "boom" in row(port, RunShard, shard.id).error_summary


def test_refreshing_the_report_remembers_the_log_once(port):
    port.refresh_report("runs/first.txt")
    port.refresh_report("runs/second.txt")
    run = row(port, Run, port.run_id_)
    assert run.log_uri == "runs/first.txt" and run.report_uri


# ---- starting a shard ------------------------------------------------------------------

from protops_catalog.store import put_structure  # noqa: E402
from protops_db import kinds  # noqa: E402
from protops_db.models import SequenceRow  # noqa: E402
from protops_db.runs import InputItem, add_run_inputs, create_run  # noqa: E402
from protops_db.workloads import create_shard  # noqa: E402
from protops_wire.dto import StartedReq, StartFailedReq  # noqa: E402

RECIPE = [{"step": "strip_gaps"}]


def started_req(runner, **changes):
    fields = dict(runner_id=runner.runner_id, endpoint="http://model:8000", model_name="mock", model_version="1.2",
                  recipe=RECIPE, prep={"recipe": RECIPE, "notes": {}, "skipped": [], "sent": 1}, nothing_to_send=False)
    return StartedReq(**{**fields, **changes})


def test_start_inputs_gives_the_shards_raw_items_labelled_for_bleaching(port):
    shard = port.get_run().shards[0]
    inputs = port.start_inputs(shard.id)
    assert inputs.had_inputs and len(inputs.items) == 1 and inputs.structures == {}
    item = inputs.items[0]
    assert item.item_id == "1" and item.sequence == "MKTAYIAK" and item.label.startswith("SEQ-")
    assert inputs.run.id == port.run_id_


def test_one_structure_shared_by_several_items_is_sent_once(world):  # noqa: F811
    with world.factory() as session:
        run = create_run(session, model_name="m", model_version="1", task="score", params={}, n_shards=1,
                         model_endpoint="http://model:8000")
        seqs = [SequenceRow.new_reference(s) for s in ("MKTAYIAK", "GGGGSS")]
        session.add_all(seqs)
        session.flush()
        structure = put_structure(session, world.storage, None, PDB, "pdb")
        session.flush()
        add_run_inputs(session, run.id, [InputItem(str(n), ((kinds.SEQUENCE, s.id), (kinds.STRUCTURE, structure.id)))
                                         for n, s in enumerate(seqs, start=1)])
        shard = create_shard(session, run.id, shard_index=0, item_from=1, item_to=2)
        session.commit()
        run_id, shard_id, structure_id = run.id, shard.id, structure.id
    world.runs.append(run_id)

    try:
        inputs = LocalRunnerPort(world.factory, run_id, world.storage).start_inputs(shard_id)
        _assert_one_shared_structure(inputs)
    finally:   # the catalog row is not the run's: the `world` fixture does not remove it
        with world.factory() as session:
            session.execute(delete(Structure).where(Structure.id == structure_id))
            session.commit()


def _assert_one_shared_structure(inputs):
    refs = {item.structure_ref for item in inputs.items}
    assert len(inputs.items) == 2 and len(refs) == 1 and list(inputs.structures) == list(refs)
    ref = refs.pop()
    assert inputs.items[0].label.endswith("+ " + ref) and inputs.items[0].structure_format == "pdb"
    assert inputs.structures[ref].text == PDB


def test_start_inputs_refuses_a_shard_that_is_not_queued(port):
    shard = port.get_run().shards[0]
    with port.session_factory() as session:
        set_shard_status(session, shard.id, "running")
        session.commit()
    with pytest.raises(Conflict, match="not queued"):
        port.start_inputs(shard.id)


def test_started_records_the_endpoint_the_bleaching_and_the_model_and_a_repeat_changes_nothing(port):
    runner, shard = runner_on(port, devices=()), port.get_run().shards[0]
    state = port.started(shard.id, started_req(runner))
    assert state.shard_status == "running" and state.model_endpoint == "http://model:8000"
    assert state.prep == {"notes": {}, "skipped": [], "sent": 1}
    run = row(port, Run, port.run_id_)
    assert run.prep["recipe"] == RECIPE and (run.model_name, run.model_version) == ("mock", "1.2")

    again = port.started(shard.id, started_req(runner, endpoint="http://other:8000"))
    assert again.model_endpoint == "http://model:8000"   # the first answer stands


def test_a_shard_with_nothing_left_to_send_succeeds_at_once(single):
    runner, shard = runner_on(single, devices=()), single.get_run().shards[0]
    state = single.started(shard.id, started_req(runner, nothing_to_send=True,
                                                 prep={"recipe": RECIPE, "notes": {}, "skipped": [{"input": "SEQ-1"}], "sent": 0}))
    # the shard is done with 0 produced; a run in which nothing at all was sent fails
    assert (state.shard_status, state.run_status) == ("succeeded", "failed") and state.model_endpoint is None


def test_a_start_failure_fails_the_shard_and_keeps_the_bleaching_notes(port):
    runner, shard = runner_on(port, devices=()), port.get_run().shards[0]
    prep = {"recipe": RECIPE, "notes": {"SEQ-1": ["strip_gaps: removed 1"]}, "skipped": [], "sent": 1}
    port.start_failed(shard.id, StartFailedReq(runner_id=runner.runner_id, summary="submit failed: boom",
                                               run_wide=False, prep=prep))
    failed = row(port, RunShard, shard.id)
    assert failed.status == "failed" and failed.error_summary == "submit failed: boom"
    assert failed.prep["notes"] == prep["notes"]
    assert row(port, Run, port.run_id_).status in ("running", "queued")   # the other shard is still queued


def test_a_run_wide_start_failure_fails_every_shard_and_names_the_first(port):
    runner, shard = runner_on(port, devices=()), port.get_run().shards[0]
    port.start_failed(shard.id, StartFailedReq(runner_id=runner.runner_id, summary="pinned model changed",
                                               run_wide=True))
    run = row(port, Run, port.run_id_)
    assert run.status == "failed" and f"{shard.hid}: pinned model changed" in run.error_summary


def test_a_taken_over_shard_can_be_restarted_or_its_cancel_finished(port, single):
    runner, shard = runner_on(port, devices=()), port.get_run().shards[0]
    port.started(shard.id, started_req(runner))
    with port.session_factory() as session:
        session.execute(update(RunShard).where(RunShard.id == shard.id).values(processed_count=3, result_cursor="3"))
        session.commit()
    state = port.restart_shard(runner.runner_id, shard.id)
    assert state.shard_status == "queued" and state.processed_count == 0 and state.result_cursor is None

    one, only = runner_on(single, devices=()), single.get_run().shards[0]
    with single.session_factory() as session:
        set_shard_status(session, only.id, "running")
        set_shard_status(session, only.id, "cancelling")
        session.commit()
    assert single.mark_cancelled(one.runner_id, only.id).shard_status == "cancelled"
