"""RUN record operations on real Postgres."""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from protops_core.tasks import UnknownTaskError
from protops_db import kinds
from protops_db.models import Run, Score, SequenceRow, Structure
from protops_db.runs import (
    InputItem,
    InvalidRunTransitionError,
    RunNotFoundError,
    add_run_inputs,
    create_run,
    get_run,
    get_run_inputs,
    list_runs,
    set_run_endpoint,
    set_run_status,
)

pytestmark = pytest.mark.integration


def new_run(session, **overrides) -> Run:
    fields = dict(model_name="mock-score", model_version="0.1.0", task="score", params={"delay_s": 0})
    return create_run(session, **{**fields, **overrides})


def test_create_run_starts_queued_with_no_timestamps_but_created(db_session):
    run = new_run(db_session)
    db_session.expire_all()

    loaded = get_run(db_session, run.id)
    assert loaded.status == "queued"
    assert loaded.input_cursor is None  # nothing fed to the model yet (will advance it)
    assert loaded.created_at is not None
    assert loaded.started_at is None and loaded.finished_at is None


def test_get_run_unknown_id(db_session):
    with pytest.raises(RunNotFoundError):
        get_run(db_session, uuid.uuid4())


def test_running_sets_started_at_once_and_terminal_sets_finished_at(db_session):
    run = new_run(db_session)
    set_run_status(db_session, run.id, "running")
    started = run.started_at
    set_run_status(db_session, run.id, "running")
    assert run.started_at == started

    set_run_status(db_session, run.id, "succeeded")
    assert run.finished_at is not None


def test_failed_records_error_summary_and_log(db_session):
    run = new_run(db_session)
    set_run_status(db_session, run.id, "failed", error_summary="container unreachable", log_uri="file:///log")
    assert (run.status, run.error_summary, run.log_uri) == ("failed", "container unreachable", "file:///log")


def test_terminal_status_is_final(db_session):
    run = new_run(db_session)
    set_run_status(db_session, run.id, "succeeded")
    with pytest.raises(InvalidRunTransitionError):
        set_run_status(db_session, run.id, "cancelling")


def test_unknown_status_rejected(db_session):
    # the DB-level ck_runs_status is covered in test_migrations.py
    run = new_run(db_session)
    with pytest.raises(ValueError):
        set_run_status(db_session, run.id, "paused")


def test_unknown_task_is_rejected_by_the_task_registry(db_session):
    with pytest.raises(UnknownTaskError, match="unknown task 'fold'; registered: generate, score"):
        new_run(db_session, task="fold")


def test_endpoint(db_session):
    run = new_run(db_session)
    set_run_endpoint(db_session, run.id, "http://localhost:8001")
    db_session.flush()
    db_session.expire_all()

    assert get_run(db_session, run.id).model_endpoint == "http://localhost:8001"


def test_list_runs_filters(db_session):
    a = new_run(db_session)
    b = new_run(db_session, model_name="mock-generate", task="generate")
    set_run_status(db_session, b.id, "running")
    db_session.flush()  # sessions don't autoflush (protops_db.database)

    ids = lambda runs: {r.id for r in runs}
    assert {a.id, b.id} <= ids(list_runs(db_session))
    assert b.id in ids(list_runs(db_session, status="running"))
    assert a.id not in ids(list_runs(db_session, status="running"))
    assert ids(list_runs(db_session, model="mock-generate")) & {a.id, b.id} == {b.id}


def _sequence_and_structure(session) -> tuple[SequenceRow, Structure]:
    sequence = SequenceRow.new_reference("MKT")
    structure = Structure(storage_uri="file:///s.pdb", format="pdb")
    session.add_all([sequence, structure])
    session.flush()
    return sequence, structure


def test_run_inputs_round_trip_in_item_order(db_session):
    sequence, structure = _sequence_and_structure(db_session)
    run = new_run(db_session)
    # the same sequence twice, under distinct item ids (N x N with a repeated sequence)
    both = ((kinds.SEQUENCE, sequence.id), (kinds.STRUCTURE, structure.id))
    items = [InputItem(str(n), both) for n in (10, 2)] + [InputItem("1", ((kinds.STRUCTURE, structure.id),))]
    add_run_inputs(db_session, run.id, items)
    db_session.expire_all()

    loaded = get_run_inputs(db_session, run.id)
    assert list(loaded) == ["1", "2", "10"]
    assert (loaded["1"].one(kinds.SEQUENCE), loaded["1"].one(kinds.STRUCTURE)) == (None, structure.id)
    assert loaded["10"].one(kinds.SEQUENCE) == sequence.id
    assert loaded["10"].refs == both  # one part per kind, ordered by kind
    assert get_run_inputs(db_session, new_run(db_session).id) == {}  # a no-input run has none


def test_an_item_with_no_refs_records_nothing(db_session):
    """An item is its refs: with none there is nothing to record, and nothing to resolve."""
    run = new_run(db_session)

    assert add_run_inputs(db_session, run.id, [InputItem("1")]) == []
    assert get_run_inputs(db_session, run.id) == {}


def test_each_item_gets_one_readable_id_shared_by_its_parts(db_session):
    """IPT-n names the item, not each thing it was given; numbers follow item order."""
    sequence, structure = _sequence_and_structure(db_session)
    run = new_run(db_session)
    both = ((kinds.SEQUENCE, sequence.id), (kinds.STRUCTURE, structure.id))
    first, second = add_run_inputs(db_session, run.id, [InputItem("1", both), InputItem("2", both[:1])])

    assert first.hid.startswith("IPT-") and second.handle == first.handle + 1
    assert sorted(p.input_type for p in first.parts) == [kinds.SEQUENCE, kinds.STRUCTURE]
    assert {p.input_id for p in first.parts} == {first.id}
    loaded = get_run_inputs(db_session, run.id)
    assert (loaded["1"].id, loaded["2"].id) == (first.id, second.id)


def test_an_item_number_is_unique_within_its_run(db_session):
    sequence, _ = _sequence_and_structure(db_session)
    run = new_run(db_session)
    add_run_inputs(db_session, run.id, [InputItem("1", ((kinds.SEQUENCE, sequence.id),))])
    with pytest.raises(IntegrityError), db_session.begin_nested():
        add_run_inputs(db_session, run.id, [InputItem("1", ((kinds.SEQUENCE, sequence.id),))])


def test_score_of_a_structure_alone(db_session):
    _, structure = _sequence_and_structure(db_session)
    run = new_run(db_session)
    db_session.add(Score(run_id=run.id, structure=structure, metric="plddt", value=0.9))
    db_session.flush()
    db_session.expire_all()

    score = db_session.get(Run, run.id).scores[0]
    assert score.sequence is None and score.structure.id == structure.id


def test_pinning_a_model_image_is_written_once_even_when_two_sessions_race(db_engine):
    """Session A updates without committing, B waits on the row; when A commits, B's WHERE no longer matches.
    Real committed sessions: the transactional `db_session` fixture is invisible to a second connection."""
    import threading

    from sqlalchemy import delete
    from sqlalchemy.orm import sessionmaker

    from protops_db.runs import pin_model_image

    factory = sessionmaker(db_engine)
    with factory() as setup:
        run_id = create_run(setup, model_name="m", model_version="1", task="score", params={}, model_image="r.io/x:latest").id
        setup.commit()
    first, second, results = factory(), factory(), {}
    try:
        results["a"] = pin_model_image(first, run_id, "r.io/x@sha256:" + "a" * 64, {"git_sha": "aaa"})   # row locked, not committed
        racer = threading.Thread(target=lambda: results.update(b=pin_model_image(second, run_id, "r.io/x@sha256:" + "b" * 64, None)))
        racer.start()
        racer.join(timeout=0.5)
        assert racer.is_alive()   # B is waiting for A's lock
        first.commit()
        racer.join(timeout=10)
        second.rollback()
        assert results == {"a": True, "b": False}
        with factory() as check:
            assert check.get(Run, run_id).model_image.endswith("a" * 64)
    finally:
        first.close()
        second.close()
        with factory() as cleanup:
            cleanup.execute(delete(Run).where(Run.id == run_id))
            cleanup.commit()
