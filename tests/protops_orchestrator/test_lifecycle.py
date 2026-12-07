"""Cancellation, crash detection and the live report."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from protops_compute import ModelEndpointError
from protops_core import ScoreValue, SequenceRecord
from protops_db.models import Score
from protops_db.runs import get_run, set_run_status
from protops_db.workloads import set_shard_status
from protops_orchestrator import Orchestrator
from protops_orchestrator.orchestrator import RELEASED, run_orchestrator
from protops_storage.local import LocalStorage

from tests.support.ports import port_on, runner_on

from .conftest import ENDPOINT, FakeCompute, ScriptedClient, page

pytestmark = pytest.mark.integration

UNREACHABLE = ModelEndpointError("GET http://model:8000/results: connection refused")


class SpyStorage(LocalStorage):
    def __init__(self, root):
        super().__init__(root)
        self.put_keys = []

    def put(self, key, data, content_type):
        self.put_keys.append(key)
        return super().put(key, data, content_type)


@pytest.fixture
def spy_storage(tmp_path):
    return SpyStorage(str(tmp_path))


def orchestrate(db_session, storage, run, pages, on_poll=None, **options):
    client = ScriptedClient(pages)
    if on_poll:
        original = client.results
        client.results = lambda since: (on_poll(len(client.since_calls)), original(since))[1]
    compute = FakeCompute(client)
    port = port_on(db_session, storage, run.id)
    status = Orchestrator(port, storage, compute, run.shards[0].id, ENDPOINT, runner_id=runner_on(port, run.shards[0].id),
                          max_failures=3, sleep=lambda s: None, **options).run()
    return status, client, compute


def report(storage, run):
    return storage.get(run.report_uri).decode()


def test_cancelling_stops_gracefully(db_session, spy_storage, refs, running_run):
    def cancel_after_first_poll(n):  # runs just before poll n+1 is answered
        if n == 0:
            set_run_status(db_session, running_run.id, "cancelling")
            db_session.flush()

    status, client, compute = orchestrate(db_session, spy_storage, running_run, [
        page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 8.0)])], "1", total=2),
        page([], "1", total=2),
    ], on_poll=cancel_after_first_poll)

    run = get_run(db_session, running_run.id)
    assert status == "cancelled" == run.status
    assert run.finished_at is not None
    assert len(client.since_calls) == 1  # no poll after the cancel was seen
    assert compute.torn_down == [ENDPOINT]
    assert run.error_summary is None
    assert "cancelled by user" in spy_storage.get(run.log_uri).decode()  # every run keeps its log
    assert "cancelled" in report(spy_storage, run)
    assert f"<h1>protops RUN-{run.handle}</h1>" in report(spy_storage, run)  # the human handle leads
    assert 'http-equiv="refresh"' not in report(spy_storage, run)  # final report stops refreshing


def test_consecutive_poll_failures_fail_the_run(db_session, spy_storage, running_run):
    status, client, compute = orchestrate(db_session, spy_storage, running_run, [UNREACHABLE] * 3)

    run = get_run(db_session, running_run.id)
    assert status == "failed" == run.status
    assert "3 consecutive failed polls" in run.error_summary
    assert run.finished_at is not None
    assert compute.torn_down == [ENDPOINT]
    log_text = spy_storage.get(run.log_uri).decode()
    assert log_text.count("poll failed") == 3 and "connection refused" in log_text
    html = report(spy_storage, run)
    assert "3 consecutive failed polls" in html and "Full run log" in html


def test_a_successful_poll_resets_the_failure_count(db_session, spy_storage, refs, running_run):
    status, _, compute = orchestrate(db_session, spy_storage, running_run, [
        UNREACHABLE, UNREACHABLE, page([], "0"), UNREACHABLE, UNREACHABLE, page([], "0", done=True),
    ])
    assert status == "succeeded"
    assert get_run(db_session, running_run.id).error_summary is None
    assert compute.torn_down == [ENDPOINT]


def test_report_is_rerendered_after_every_poll_under_one_key(db_session, spy_storage, refs, running_run):
    orchestrate(db_session, spy_storage, running_run, [
        page([], "0", total=2), UNREACHABLE, page([], "0", total=2), page([], "0", done=True, total=2),
    ])

    run = get_run(db_session, running_run.id)
    report_puts = [k for k in spy_storage.put_keys if k.endswith("report.html")]
    assert report_puts == [f"runs/RUN-{run.handle}/report.html"] * 5  # 4 polls (incl. the done page) + the final render
    assert run.report_uri.endswith(f"runs/RUN-{run.handle}/report.html")  # named by handle, not uuid
    html = report(spy_storage, run)
    assert "succeeded" in html and "0 / 2" in html


def test_live_report_refreshes_itself(db_session, spy_storage, running_run):
    reports = []

    def capture(n):
        run = get_run(db_session, running_run.id)
        if run.report_uri:
            reports.append(spy_storage.get(run.report_uri).decode())

    orchestrate(db_session, spy_storage, running_run, [page([], "0"), page([], "0", done=True)], on_poll=capture)
    assert '<meta http-equiv="refresh" content="5">' in reports[0]


def test_every_run_keeps_a_full_log_including_skipped_item_warnings(db_session, spy_storage, refs, running_run):
    unknown = SequenceRecord(item_id="99", sequence="MKT",
                             scores=[ScoreValue(metric="length", value=3.0)])
    status, _, _ = orchestrate(db_session, spy_storage, running_run, [page([unknown], "1", done=True)])

    run = get_run(db_session, running_run.id)
    assert status == "succeeded" and run.log_uri.endswith(f"runs/RUN-{run.handle}/log.txt")
    log_text = spy_storage.get(run.log_uri).decode()
    assert "orchestrator started" in log_text and "is not one of this run's input items; skipped" in log_text
    assert "done:" in log_text
    assert "Full run log" in report(spy_storage, run)  # linked from the report while it's live too


def test_log_is_republished_with_the_report_under_one_key(db_session, spy_storage, refs, running_run):
    orchestrate(db_session, spy_storage, running_run, [page([], "0"), page([], "0", done=True)])
    log_puts = [k for k in spy_storage.put_keys if k.endswith("log.txt")]
    assert log_puts and set(log_puts) == {f"runs/RUN-{running_run.handle}/log.txt"}   # one key, however many uploads
    assert len(log_puts) <= 3   # at most: each of 2 polls (incl. the done page) + the final publish; idle ones are skipped


@pytest.fixture
def own_session(db_session):
    """A session like the orchestrator's own: its rollback (on a crash) must not undo the test's fixtures,
    so it joins the test transaction through a savepoint."""
    session = Session(bind=db_session.connection(), join_transaction_mode="create_savepoint")
    yield session
    session.close()


def test_a_crash_marks_the_run_failed_and_publishes_the_log(own_session, spy_storage, running_run):
    client = ScriptedClient([RuntimeError("database went away")])  # not a ModelEndpointError: a real crash

    with pytest.raises(RuntimeError, match="database went away"):
        port = port_on(own_session, spy_storage, running_run.id)
        run_orchestrator(port, spy_storage, FakeCompute(client), running_run.shards[0].id, ENDPOINT,
                         runner_id=runner_on(port, running_run.shards[0].id), sleep=lambda s: None)

    run = get_run(own_session, running_run.id)
    assert (run.status, run.shards[0].status) == ("failed", "failed")
    assert run.error_summary == f"{run.shards[0].hid}: orchestrator crashed: database went away"
    log_text = spy_storage.get(run.log_uri).decode()
    assert "orchestrator crashed" in log_text and "Traceback" in log_text


def test_a_crash_after_the_run_is_terminal_leaves_it_alone(db_session, own_session, spy_storage, running_run):
    set_run_status(db_session, running_run.id, "succeeded")
    set_shard_status(db_session, running_run.shards[0].id, "succeeded")
    db_session.flush()

    def no_client(url):
        raise RuntimeError("boom")

    class Exploding(FakeCompute):
        def __init__(self):
            super().__init__(None)
            self.client_factory = no_client

    with pytest.raises(RuntimeError):
        port = port_on(own_session, spy_storage, running_run.id)
        run_orchestrator(port, spy_storage, Exploding(), running_run.shards[0].id, ENDPOINT,
                         runner_id=runner_on(port, running_run.shards[0].id))
    assert get_run(own_session, running_run.id).status == "succeeded"


def test_a_run_finished_in_one_poll_commits_its_report_with_succeeded(db_session, spy_storage, refs, running_run):
    """Regression (seen as an e2e flake): the last page committed `succeeded` before the report
    existed, so a reader in between found a finished run with `report_uri` None."""
    client = ScriptedClient([page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 8.0)])], "1", done=True)])
    port = port_on(db_session, spy_storage, running_run.id)
    orchestrator = Orchestrator(port, spy_storage, FakeCompute(client), running_run.shards[0].id, ENDPOINT,
                                runner_id=runner_on(port, running_run.shards[0].id))

    orchestrator.poll_once("0")  # its own commit, before _finish

    run = get_run(db_session, running_run.id)
    assert run.status == "succeeded"
    assert run.report_uri and run.log_uri and "succeeded" in report(spy_storage, run)


def test_the_bleaching_outcome_is_in_the_run_log_and_the_report(db_session, spy_storage, running_run):
    """What bleaching did at submit (RUN.prep) is copied into the log and shown in the report."""
    running_run.prep = {"recipe": [{"step": "drop_water"}], "notes": {"STR-3": ["drop_water: removed 3 HOH"]},
                        "skipped": [{"input": "SEQ-9", "step": "reject_outside_alphabet", "reason": "X at position 6"}]}
    db_session.flush()

    orchestrate(db_session, spy_storage, running_run, [page([], "0", done=True)])

    run = get_run(db_session, running_run.id)
    log_text = spy_storage.get(run.log_uri).decode()
    assert "bleaching: drop_water; 1 input skipped" in log_text
    assert "bleaching: SEQ-9 skipped by reject_outside_alphabet: X at position 6" in log_text
    html = report(spy_storage, run)
    assert "<h2>Bleaching</h2>" in html and "STR-3: drop_water: removed 3 HOH" in html


# --- runners: ownership and handing a shard back ----------------------------


def test_a_runner_that_lost_its_shard_writes_nothing_more(db_session, spy_storage, refs, running_run):
    """Takeover is exactly once because each page's transaction checks the shard is still ours."""
    port = port_on(db_session, spy_storage, running_run.id)
    shard = running_run.shards[0]
    me = runner_on(port, host="lab-1")
    heir = runner_on(port, shard.id, host="lab-1")   # took the shard over while I was asleep
    client = ScriptedClient([page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 8.0)])], "1")])

    status = Orchestrator(port, spy_storage, FakeCompute(client), shard.id, ENDPOINT, runner_id=me,
                          sleep=lambda s: None).run()

    assert status == RELEASED
    assert db_session.scalar(select(func.count()).select_from(Score)) == 0 and shard.result_cursor is None


def test_should_stop_hands_the_shard_back_without_teardown(db_session, spy_storage, running_run):
    client = ScriptedClient([])
    compute = FakeCompute(client)

    port = port_on(db_session, spy_storage, running_run.id)
    status = Orchestrator(port, spy_storage, compute, running_run.shards[0].id, ENDPOINT,
                          runner_id=runner_on(port, running_run.shards[0].id), should_stop=lambda: True).run()

    assert status == RELEASED and client.since_calls == [] and compute.torn_down == []   # its model may be adopted
    assert running_run.shards[0].status == "running"


def test_a_crash_in_storage_still_marks_the_run_failed(own_session, tmp_path, running_run):
    """Seen in the e2e: the runner couldn't write storage, so publishing the log failed too, and the
    status change went down with it: the run stayed `running` forever."""
    class BrokenStorage(LocalStorage):
        def put(self, key, data, content_type):
            raise PermissionError(f"Permission denied: {key}")

    client = ScriptedClient([page([], "0")])
    with pytest.raises(PermissionError):
        broken = BrokenStorage(str(tmp_path))
        port = port_on(own_session, broken, running_run.id)
        run_orchestrator(port, broken, FakeCompute(client), running_run.shards[0].id, ENDPOINT,
                         runner_id=runner_on(port, running_run.shards[0].id), sleep=lambda s: None)

    run = get_run(own_session, running_run.id)
    assert run.status == "failed" and "Permission denied" in run.error_summary and run.log_uri is None


def test_a_model_that_crashed_fails_the_run_at_once_with_its_own_error(db_session, spy_storage, running_run):
    """Retrying a model whose task raised can't help; say what it said and where its output is."""
    from protops_compute import ModelRunFailedError

    crashed = ModelRunFailedError("GET …/results -> 500", "RuntimeError: CUDA out of memory")
    status, client, compute = orchestrate(db_session, spy_storage, running_run, [crashed])

    run = get_run(db_session, running_run.id)
    assert status == "failed" and len(client.since_calls) == 1      # no retries
    assert run.error_summary == (f"{run.shards[0].hid}: model failed: RuntimeError: CUDA out of memory "
                                 f"(its output: protops run logs {run.hid} --model)")
    assert compute.torn_down == [ENDPOINT]


def test_under_a_hold_a_failed_shard_keeps_its_model_and_says_how_to_look(db_session, spy_storage, running_run):
    """--hold-on-failure: the orchestrator leaves the model up (its runner stops it later)."""
    from protops_compute import ModelRunFailedError

    crashed = ModelRunFailedError("GET …/results -> 500", "RuntimeError: CUDA out of memory")
    status, _, compute = orchestrate(db_session, spy_storage, running_run, [crashed], hold_on_failure_s=1800)

    run = get_run(db_session, running_run.id)
    assert status == "failed" and compute.torn_down == []
    assert (f"model kept for inspection for 30m 00s (--hold-on-failure): protops run shell {run.hid} --shard 0"
            in spy_storage.get(run.log_uri).decode())
