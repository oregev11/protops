"""seed(): demo data across every table, idempotent.

Real Postgres, not the rollback-isolated db_session, since seed()
manages its own engine/session/commit exactly like it does when run for
real by the `seed` role; the fixture deletes what it committed.
"""

import pytest

from protops_app.seed import DEMO_SEQUENCE_ID, VARIANTS, mutate, seed
from protops_db.database import make_session_factory
from protops_db import kinds
from protops_db.models import Run, RunInput, RunInputPart, Score, SequenceRow, Structure
from protops_storage.local import LocalStorage


def test_mutate_applies_one_based_point_mutations():
    assert mutate("TTCCPS", ["T1A", "P5G"]) == "ATCCGS"


def test_mutate_rejects_a_wrong_wild_type():
    with pytest.raises(ValueError, match="residue 1 is T"):
        mutate("TTCCPS", ["A1G"])


@pytest.fixture
def seeded(db_engine, tmp_path):
    storage = LocalStorage(str(tmp_path))
    seed(storage=storage)
    seed(storage=storage)  # must not duplicate
    session = make_session_factory(db_engine)()
    yield session, storage
    session.rollback()
    for model in (Score, Structure, SequenceRow, RunInputPart, RunInput, Run):
        session.query(model).delete()
    session.commit()
    session.close()


@pytest.mark.integration
def test_seed_fills_every_table_once(seeded):
    session, _ = seeded
    counts = {m.__tablename__: session.query(m).count() for m in (SequenceRow, Structure, Run, Score)}
    assert counts == {"sequences": 1 + len(VARIANTS), "structures": 1, "runs": 2, "scores": 1 + len(VARIANTS)}


@pytest.mark.integration
def test_seed_tells_a_generate_then_score_story(seeded):
    session, _ = seeded
    reference = session.get(SequenceRow, DEMO_SEQUENCE_ID)
    generate = session.query(Run).filter_by(task="generate").one()
    score = session.query(Run).filter_by(task="score").one()
    derived = session.query(SequenceRow).filter(SequenceRow.run_id == generate.id).all()
    made_from = {
        d.id: session.get(RunInput, d.input_item_id).parts[0].ref_id
        for d in derived
    }

    assert reference.is_reference and reference.source == "pdb"
    assert {r.status for r in (generate, score)} == {"succeeded"}
    assert len(derived) == len(VARIANTS)
    # every variant records what it was made from, and one is chained off another variant
    assert set(made_from.values()) <= {reference.id, *made_from}
    assert any(parent in made_from for parent in made_from.values())
    assert {p.input_type for p in session.query(RunInputPart).all()} == {kinds.SEQUENCE}
    assert all(d.input_item_id is not None for d in derived)  # every variant points at its IPT-n
    assert {s.run_id for s in score.scores} == {score.id}
    assert {s.sequence_id for s in score.scores} == {reference.id, *(d.id for d in derived)}


@pytest.mark.integration
def test_seed_stores_the_structure_file(seeded):
    session, storage = seeded
    structure = session.query(Structure).one()
    assert structure.sequence_id == DEMO_SEQUENCE_ID
    assert storage.get(structure.storage_uri).startswith(b"HEADER")
