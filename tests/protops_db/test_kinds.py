"""The input-kind registry: what `RUN_ITEM.kind` may hold and how a `(kind, ref_id)`
pair becomes a row. `ref_id` has no foreign key, so the behaviour on a dangling ref is a
contract, not an accident — it is pinned here."""

import uuid

import pytest

from protops_db import kinds
from protops_db.models import SequenceRow, Structure


def test_the_registered_kinds_are_the_catalog_objects_a_run_consumes():
    assert kinds.kind_names() == ["sequence", "structure"]
    assert kinds.table_for(kinds.SEQUENCE) is SequenceRow
    assert kinds.table_for(kinds.STRUCTURE) is Structure


def test_an_unknown_kind_names_the_ones_that_exist():
    with pytest.raises(kinds.UnknownKindError, match="unknown input kind 'msa'; registered: sequence, structure"):
        kinds.table_for("msa")


def test_registering_a_kind_needs_no_change_to_run_input_parts():
    """The extension point: a new input kind is a table plus this call."""
    try:
        kinds.register_kind("backbone", Structure)
        assert "backbone" in kinds.kind_names()
        assert kinds.table_for("backbone") is Structure
    finally:
        kinds._KINDS.pop("backbone", None)
    assert kinds.kind_names() == ["sequence", "structure"]


@pytest.mark.integration
def test_resolve_returns_the_row_a_pair_names(db_session):
    row = SequenceRow.new_reference("MKT", source="test")
    db_session.add(row)
    db_session.flush()

    assert kinds.resolve(db_session, kinds.SEQUENCE, row.id) is row


@pytest.mark.integration
def test_a_dangling_ref_resolves_to_none_rather_than_raising(db_session):
    """No FK enforces `ref_id`, so this is the one place a stale pair surfaces."""
    assert kinds.resolve(db_session, kinds.SEQUENCE, uuid.uuid4()) is None


@pytest.mark.integration
def test_hids_maps_refs_of_several_kinds_to_their_human_ids(db_session):
    sequence = SequenceRow.new_reference("MKT", source="test")
    structure = Structure(storage_uri="file:///a.pdb", format="pdb")
    db_session.add_all([sequence, structure])
    db_session.flush()

    found = kinds.hids(db_session, [(kinds.SEQUENCE, sequence.id), (kinds.STRUCTURE, structure.id)])

    assert found == {sequence.id: sequence.hid, structure.id: structure.hid}
    assert found[sequence.id].startswith("SEQ-") and found[structure.id].startswith("STR-")


@pytest.mark.integration
def test_hids_leaves_out_a_ref_that_no_longer_exists(db_session):
    """Callers render what came back, so a dangling ref drops out instead of breaking the page."""
    assert kinds.hids(db_session, [(kinds.SEQUENCE, uuid.uuid4())]) == {}
