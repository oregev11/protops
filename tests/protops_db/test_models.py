"""Tests for the `SequenceRow` domain class.

Round-trips reference and derived sequences through the shared
`db_session` fixture (tests/conftest.py) — a real, disposable
Postgres, not SQLite. `session.expire_all()` forces each reload to hit
the database again rather than just returning the same Python object
from the session's identity map, so these are real round-trips.
"""

import pytest

from protops_core.sequence import SequenceRecord
from protops_db import kinds
from protops_db.models import Run, RunInput, SequenceRow
from protops_db.runs import InputItem, add_run_inputs

pytestmark = pytest.mark.integration



def _run(db_session) -> Run:
    """A flushed run, so a generated sequence has one to belong to."""
    run = Run(model_name="mock", model_version="0.1", task="generate", status="succeeded")
    db_session.add(run)
    db_session.flush()
    return run


def _input(db_session, run: Run, refs=None) -> RunInput:
    """Input item "1" of `run` (IPT-n), given `refs` — by default a fresh reference sequence."""
    if refs is None:
        parent = SequenceRow.new_reference("MKT...", source="test")
        db_session.add(parent)
        db_session.flush()
        refs = [(kinds.SEQUENCE, parent.id)]
    (item,) = add_run_inputs(db_session, run.id, [InputItem("1", tuple(refs))])
    return item


def test_reference_sequence_round_trip(db_session):
    ref = SequenceRow.new_reference(
        "MKT...",
        source="uniprot",
        organism="Homo sapiens",
        annotations={"accession": "P12345"},
    )
    db_session.add(ref)
    db_session.flush()
    ref_id = ref.id

    db_session.expire_all()
    loaded = db_session.get(SequenceRow, ref_id)
    assert loaded is not None
    assert loaded.is_reference
    assert not loaded.is_derived
    assert loaded.run_id is None  # no run made it
    assert loaded.source == "uniprot"
    assert loaded.organism == "Homo sapiens"
    assert loaded.annotations == {"accession": "P12345"}
    assert loaded.sequence == "MKT..."


def test_derived_sequence_round_trip(db_session):
    run = _run(db_session)
    item = _input(db_session, run)

    derived = SequenceRow.new_derived("MKV...", run_id=run.id, input_item_id=item.id)
    db_session.add(derived)
    db_session.flush()
    derived_id = derived.id

    db_session.expire_all()
    loaded = db_session.get(SequenceRow, derived_id)
    assert loaded is not None
    assert loaded.is_derived
    assert not loaded.is_reference
    assert (loaded.run_id, loaded.input_item_id) == (run.id, item.id)  # its lineage is that input item
    assert loaded.source is None
    assert loaded.organism is None
    assert loaded.annotations is None
    assert loaded.sequence == "MKV..."


def test_a_generated_sequence_can_be_the_input_of_a_later_run(db_session):
    """Generate → score chains: a run item may name a sequence another run produced."""
    first = _run(db_session)
    gen1 = SequenceRow.new_derived("MKV...", run_id=first.id, input_item_id=_input(db_session, first).id)
    db_session.add(gen1)
    db_session.flush()

    second = _run(db_session)
    second_item = _input(db_session, second, [(kinds.SEQUENCE, gen1.id)])
    gen2 = SequenceRow.new_derived("MKW...", run_id=second.id, input_item_id=second_item.id)
    db_session.add(gen2)
    db_session.flush()
    gen1_id, gen2_id = gen1.id, gen2.id

    db_session.expire_all()
    loaded = db_session.get(SequenceRow, gen2_id)
    assert loaded.is_derived and loaded.run_id == second.id

    item = db_session.get(RunInput, loaded.input_item_id)
    assert [p.ref_id for p in item.parts] == [gen1_id]  # what gen2 was made from
    assert db_session.get(SequenceRow, gen1_id).is_derived


def test_reference_sequence_to_record_includes_reference_fields(db_session):
    ref = SequenceRow.new_reference(
        "MKT...", source="uniprot", organism="Homo sapiens", annotations={"accession": "P12345"}
    )
    db_session.add(ref)
    db_session.flush()

    record = ref.to_record()
    assert record.item_id == str(ref.id)
    assert record.sequence == "MKT..."
    assert record.source == "uniprot"
    assert record.organism == "Homo sapiens"
    assert record.annotations == {"accession": "P12345"}
    assert record.scores == []


def test_derived_sequence_to_record_omits_reference_fields(db_session):
    ref = SequenceRow.new_reference("MKT...", source="uniprot")
    db_session.add(ref)
    db_session.flush()
    run = _run(db_session)
    derived = SequenceRow.new_derived("MKV...", run_id=run.id, input_item_id=_input(db_session, run).id)
    db_session.add(derived)
    db_session.flush()

    record = derived.to_record()
    assert record.sequence == "MKV..."
    assert record.source is None
    assert record.organism is None
    assert record.annotations is None
    assert record.parent_id is None  # lineage is the run item, not a field of the record


def test_from_record_builds_a_new_reference_sequence(db_session):
    record = SequenceRecord(
        item_id=None, sequence="MKT...", source="uniprot", organism="Homo sapiens"
    )
    built = SequenceRow.from_record(record)
    db_session.add(built)
    db_session.flush()

    assert built.is_reference
    assert built.sequence == "MKT..."
    assert built.source == "uniprot"
    assert built.organism == "Homo sapiens"


def test_from_record_builds_a_generated_sequence_when_a_run_is_given(db_session):
    run = _run(db_session)

    record = SequenceRecord(item_id=None, sequence="MKV...")
    item = _input(db_session, run)
    built = SequenceRow.from_record(record, run_id=run.id, input_item_id=item.id)
    db_session.add(built)
    db_session.flush()

    assert built.is_derived
    assert (built.run_id, built.input_item_id) == (run.id, item.id)
    assert built.sequence == "MKV..."
