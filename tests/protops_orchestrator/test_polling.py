"""Orchestrator polling loop + writes, against canned /results pages and
real Postgres."""

from pathlib import Path

import pytest
from sqlalchemy import event, func, select

from protops_core import ScoreValue, SequenceRecord
from protops_db import kinds
from protops_db.models import RunInput, Score, SequenceRow, Structure
from protops_db.runs import get_run
from protops_orchestrator import Orchestrator

from tests.support.ports import port_on, runner_on

from .conftest import ENDPOINT, FakeCompute, ScriptedClient, item_of, page

pytestmark = pytest.mark.integration

PDB = (Path(__file__).parents[1] / "protops_catalog/fixtures/pdb_1CRN.pdb").read_text()


def scored(item_id, value):
    """A score output for input item `item_id` ("1" is refs[0], "2" is refs[1])."""
    return SequenceRecord(item_id=item_id, scores=[ScoreValue("length", value)])


def orchestrate(db_session, storage, run, pages):
    client = ScriptedClient(pages)
    compute = FakeCompute(client)
    sleeps = []
    port = port_on(db_session, storage, run.id)
    status = Orchestrator(port, storage, compute, run.shards[0].id, ENDPOINT, runner_id=runner_on(port, run.shards[0].id),
                          poll_interval_s=2.0, max_interval_s=5.0, sleep=sleeps.append).run()
    return status, client, compute, sleeps


def test_cursor_advances_across_polls_and_done_finishes_the_run(db_session, storage, refs, running_run):
    status, client, compute, sleeps = orchestrate(db_session, storage, running_run, [
        page([scored("1", 8.0)], "1", total=2),
        page([], "1", total=2),
        page([], "1", total=2),
        page([scored("2", 6.0)], "2", done=True, total=2),
    ])

    assert status == "succeeded"
    assert client.since_calls == ["0", "1", "1", "1"]
    assert sleeps == [2.0, 3.0, 4.5]  # reset after items, x1.5 backoff while empty
    run = get_run(db_session, running_run.id)
    assert (run.processed_count, run.produced_count, run.total_expected) == (2, 2, 2)  # the shard's, rolled up
    assert (run.status, run.shards[0].status, run.shards[0].result_cursor) == ("succeeded", "succeeded", "2")
    assert run.finished_at is not None
    assert compute.torn_down == [ENDPOINT]
    assert {(s.sequence_id, s.value) for s in db_session.scalars(select(Score))} == {(refs[0].id, 8.0), (refs[1].id, 6.0)}
    assert {item_of(db_session, s) for s in db_session.scalars(select(Score))} == {"1", "2"}  # each names its item


def test_resumes_from_the_persisted_cursor(db_session, storage, refs, running_run):
    shard = running_run.shards[0]
    shard.result_cursor, shard.processed_count = "5", 5
    db_session.flush()  # the orchestrator re-reads the shard row each iteration
    _, client, _, _ = orchestrate(db_session, storage, running_run, [page([], "5", done=True)])
    assert client.since_calls == ["5"]
    assert get_run(db_session, running_run.id).processed_count == 5


def test_one_insert_per_table_per_poll(db_session, storage, refs, running_run):
    inserts = []
    conn = db_session.connection()
    listener = lambda *args: inserts.append(args[2].split("(")[0].strip()) if args[2].startswith("INSERT") else None
    event.listen(conn, "before_cursor_execute", listener)
    try:
        items = [SequenceRecord(item_id=None, parent_id="1", sequence=f"MKTAYIA{c}") for c in "CDEFG"]
        orchestrate(db_session, storage, running_run, [page(items, "5", done=True)])
    finally:
        event.remove(conn, "before_cursor_execute", listener)
    inserts = [i for i in inserts if i not in ("INSERT INTO compute_hosts", "INSERT INTO runners")]   # the test's runner
    assert inserts == ["INSERT INTO sequences"]  # 5 rows, one statement


def test_generate_outputs_belong_to_the_item_they_came_from(db_session, storage, refs, running_run):
    items = [SequenceRecord(item_id=None, parent_id="1", sequence="MKTAYIAR"),
             SequenceRecord(item_id=None, sequence="ACDE")]
    orchestrate(db_session, storage, running_run, [page(items, "2", done=True)])

    new = db_session.scalars(select(SequenceRow).where(SequenceRow.run_id == running_run.id)).all()
    by_seq = {r.sequence: r for r in new}
    assert item_of(db_session, by_seq["MKTAYIAR"]) == "1"  # item 1 holds refs[0], so that is what it came from
    assert by_seq["ACDE"].input_item_id is None  # generated from nothing
    item = db_session.get(RunInput, by_seq["MKTAYIAR"].input_item_id)
    assert [(p.input_type, p.ref_id) for p in item.parts] == [(kinds.SEQUENCE, refs[0].id)]
    assert item.hid.startswith("IPT-")


def test_structure_payloads_go_to_storage(db_session, storage, refs, running_run):
    item = SequenceRecord(item_id=None, parent_id="1", sequence="TTCC", structure=PDB,
                          structure_format="pdb")
    orchestrate(db_session, storage, running_run, [page([item], "1", done=True)])

    structure = db_session.scalars(select(Structure).where(Structure.run_id == running_run.id)).one()
    assert storage.get(structure.storage_uri).decode() == PDB
    assert item_of(db_session, structure) == "1"  # the item whose sequence it was folded for


def test_error_and_unknown_items_are_skipped_but_counted(db_session, storage, refs, running_run):
    items = [
        SequenceRecord(item_id="1", status="error", error="NaN"),
        SequenceRecord(item_id="99", scores=[ScoreValue("length", 1.0)]),  # not an input item
        scored("2", 6.0),
    ]
    orchestrate(db_session, storage, running_run, [page(items, "3", done=True)])

    assert db_session.scalar(select(func.count()).select_from(Score)) == 1
    assert get_run(db_session, running_run.id).processed_count == 3


def test_stops_without_polling_when_the_run_is_no_longer_running(db_session, storage, running_run):
    running_run.status = "cancelled"
    db_session.flush()
    status, client, compute, _ = orchestrate(db_session, storage, running_run, [])
    assert status == "cancelled" and client.since_calls == [] and compute.torn_down == []
