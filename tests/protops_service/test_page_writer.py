"""Writer: every output resolves through the run's input manifest (run_inputs), for each
input shape."""

from pathlib import Path

import pytest
from sqlalchemy import select

from protops_core import ScoreValue, SequenceRecord
from protops_db import kinds
from protops_db.models import RunInput, Score, SequenceRow, Structure
from protops_db.runs import InputItem, add_run_inputs, create_run
from protops_service.page_writer import write_page
from protops_storage.local import LocalStorage

from .conftest import item_of

pytestmark = pytest.mark.integration

PDB = (Path(__file__).parents[1] / "protops_catalog/fixtures/pdb_1CRN.pdb").read_text()


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(str(tmp_path))


@pytest.fixture
def catalog(db_session):
    """Two sequences and two structures to build input items from."""
    seqs = [SequenceRow.new_reference(s) for s in ("MKTAYIAK", "GGGGSS")]
    structs = [Structure(storage_uri=f"file:///{n}.pdb", format="pdb") for n in ("a", "b")]
    db_session.add_all([*seqs, *structs])
    db_session.flush()
    return seqs, structs


def run_with(session, task, items):
    """A run whose manifest is `items`: [(sequence | None, structure | None), ...] numbered 1..n."""
    run = create_run(session, model_name="m", model_version="1", task=task, params={})
    add_run_inputs(session, run.id, [
        InputItem(str(n), tuple((kind, row.id) for kind, row in
                                ((kinds.SEQUENCE, seq), (kinds.STRUCTURE, struct)) if row is not None))
        for n, (seq, struct) in enumerate(items, start=1)
    ])
    return run


def scored(item_id, value=1.0):
    return SequenceRecord(item_id=item_id, scores=[ScoreValue("plddt", value)])


def scores(session, run):
    return {(s.sequence_id, s.structure_id, s.value) for s in session.scalars(select(Score).where(Score.run_id == run.id))}


def test_sequence_only_items_score_their_sequence(db_session, storage, catalog):
    (a, b), _ = catalog
    run = run_with(db_session, "score", [(a, None), (b, None)])

    write_page(db_session, storage, run.id, [scored("1", 0.1), scored("2", 0.2)])

    assert scores(db_session, run) == {(a.id, None, 0.1), (b.id, None, 0.2)}


def test_structure_only_items_score_their_structure(db_session, storage, catalog):
    """Used to crash the insert: there's no sequence to hang the score on."""
    _, (s, t) = catalog
    run = run_with(db_session, "score", [(None, s), (None, t)])

    out = write_page(db_session, storage, run.id, [scored("1", 0.1), scored("2", 0.2)])

    assert out.problems == []
    assert scores(db_session, run) == {(None, s.id, 0.1), (None, t.id, 0.2)}


def test_n_by_n_scores_each_pair(db_session, storage, catalog):
    (a, b), (s, t) = catalog
    run = run_with(db_session, "score", [(a, s), (b, t)])

    write_page(db_session, storage, run.id, [scored("1", 0.1), scored("2", 0.2)])

    assert scores(db_session, run) == {(a.id, s.id, 0.1), (b.id, t.id, 0.2)}


def test_n_by_1_and_a_repeated_sequence_stay_distinct_items(db_session, storage, catalog):
    """Sequence a against two structures, and structure s used by two sequences: three distinct scores."""
    (a, b), (s, t) = catalog
    run = run_with(db_session, "score", [(a, s), (a, t), (b, s)])

    write_page(db_session, storage, run.id, [scored("1", 0.1), scored("2", 0.2), scored("3", 0.3)])

    assert scores(db_session, run) == {(a.id, s.id, 0.1), (a.id, t.id, 0.2), (b.id, s.id, 0.3)}


def test_n_generated_outputs_per_item_derive_from_its_sequence(db_session, storage, catalog):
    (a, _), (s, _) = catalog
    run = run_with(db_session, "generate", [(a, s)])
    outputs = [SequenceRecord(item_id=None, parent_id="1", sequence=f"MKTAYIA{c}") for c in "CDE"]

    write_page(db_session, storage, run.id, outputs)

    generated = db_session.scalars(select(SequenceRow).where(SequenceRow.run_id == run.id)).all()
    assert sorted(r.sequence for r in generated) == ["MKTAYIAC", "MKTAYIAD", "MKTAYIAE"]
    assert {item_of(db_session, r) for r in generated} == {"1"}  # all three came out of item 1
    assert _made_from(db_session, run, generated[0]) == {(kinds.SEQUENCE, a.id), (kinds.STRUCTURE, s.id)}


def test_sequences_generated_from_a_structure_only_item_record_their_backbone(db_session, storage, catalog):
    """Inverse folding: the design names the structure it was designed for, which a single
    parent sequence column could never point at."""
    _, (s, _) = catalog
    run = run_with(db_session, "generate", [(None, s)])

    out = write_page(db_session, storage, run.id, [SequenceRecord(item_id=None, parent_id="1", sequence="MKV")])

    [row] = db_session.scalars(select(SequenceRow).where(SequenceRow.run_id == run.id)).all()
    assert (row.sequence, out.problems) == ("MKV", [])
    assert _made_from(db_session, run, row) == {(kinds.STRUCTURE, s.id)}


def test_a_generated_sequence_with_no_parent_belongs_to_no_item(db_session, storage, catalog):
    """A model that generates from nothing: the run made it, but no input item did."""
    (a, _), _ = catalog
    run = run_with(db_session, "generate", [(a, None)])

    write_page(db_session, storage, run.id, [SequenceRecord(item_id=None, sequence="ACDE")])

    [row] = db_session.scalars(select(SequenceRow).where(SequenceRow.run_id == run.id)).all()
    assert (row.run_id, row.input_item_id) == (run.id, None)


def test_a_folded_structure_links_to_the_items_sequence_and_takes_its_scores(db_session, storage, catalog):
    """A folding model returns a structure for the input sequence, plus its confidence. It keeps the input's
    `item_id` (the esm_if shape, `item_id=None, parent_id=item`, would insert a duplicate sequence)."""
    (a, _), _ = catalog
    run = run_with(db_session, "generate", [(a, None)])
    folded = SequenceRecord(item_id="1", structure=PDB, structure_format="pdb", scores=[ScoreValue("plddt", 0.8)])

    write_page(db_session, storage, run.id, [folded])

    structure = db_session.scalars(select(Structure).where(Structure.run_id == run.id)).one()
    assert structure.sequence_id == a.id
    assert scores(db_session, run) == {(a.id, structure.id, 0.8)}
    assert db_session.scalars(select(SequenceRow).where(SequenceRow.run_id == run.id)).all() == []  # no copy of the input


def test_a_relaxed_structure_of_a_structure_only_item_is_stored_and_takes_its_scores(db_session, storage, catalog):
    """Relaxation: a backbone in, a structure out. No sequence to link it to, but it is stamped with its input item."""
    _, (s, _) = catalog
    run = run_with(db_session, "generate", [(None, s)])
    relaxed = SequenceRecord(item_id="1", structure=PDB, structure_format="pdb", scores=[ScoreValue("rosetta_relax_total_score", -250.5)])

    out = write_page(db_session, storage, run.id, [relaxed])

    structure = db_session.scalars(select(Structure).where(Structure.run_id == run.id)).one()
    assert out.problems == [] and structure.sequence_id is None and structure.input_item_id is not None
    assert scores(db_session, run) == {(None, structure.id, -250.5)}


def _made_from(session, run, row) -> set:
    """What `row`'s input item (IPT-n) was given — the lineage that replaced `parent_id`."""
    item = session.get(RunInput, row.input_item_id)
    assert item.run_id == run.id
    return {(p.input_type, p.ref_id) for p in item.parts}


def test_keys_outside_the_manifest_are_skipped_with_a_problem(db_session, storage, catalog):
    (a, _), _ = catalog
    run = run_with(db_session, "score", [(a, None)])

    out = write_page(db_session, storage, run.id, [
        scored("7"),
        SequenceRecord(item_id=None, parent_id="8", sequence="MKV"),
    ])

    assert scores(db_session, run) == set()
    assert out.problems == [
        "item_id 7 is not one of this run's input items; skipped",
        "parent_id 8 is not one of this run's input items; skipped",
    ]
