"""Tests for the detail endpoints the web UI uses, on real Postgres."""

import pytest

from protops_db import kinds
from protops_db.models import Run, SequenceRow, Structure
from protops_db.runs import InputItem, add_run_inputs

pytestmark = pytest.mark.integration


@pytest.fixture
def structure(db_api, db_session, pdb_1crn):
    sequence = SequenceRow.new_reference("TTCCPSIVAR", source="pdb", annotations={"pdb_id": "1CRN"})
    uri = db_api.storage.put("structures/1crn.pdb", pdb_1crn.encode(), "chemical/x-pdb")
    structure = Structure(sequence=sequence, storage_uri=uri, format="pdb")
    db_session.add_all([sequence, structure])
    db_session.flush()
    return structure


def test_get_sequence_includes_lineage_and_structures(db_api, db_session, structure):
    """A design's `parents` is whatever its run item held — here the sequence it came from."""
    run = Run(model_name="mock", model_version="0.1", task="generate", status="succeeded")
    db_session.add(run)
    db_session.flush()
    (item,) = add_run_inputs(db_session, run.id, [InputItem("1", ((kinds.SEQUENCE, structure.sequence_id),))])
    derived = SequenceRow.new_derived("TTCCPSIVAK", run_id=run.id, input_item_id=item.id)
    db_session.add(derived)
    db_session.flush()

    reference = db_api.get(f"/api/sequences/{structure.sequence_id}").json()
    child = db_api.get(f"/api/sequences/{derived.id}").json()

    assert reference["item_id"] == str(structure.sequence_id)
    assert reference["annotations"] == {"pdb_id": "1CRN"}
    assert reference["parents"] == []  # imported: no run made it
    assert reference["structures"] == [{"id": str(structure.id), "format": "pdb"}]
    assert child["parents"] == [
        {"kind": "sequence", "id": str(structure.sequence_id), "hid": structure.sequence.hid}
    ]
    assert child["structures"] == []


def test_a_sequence_designed_from_a_structure_names_its_backbone(db_api, db_session, structure):
    """Inverse folding: the item holds only a backbone, which `parent_id` could never point at."""
    run = Run(model_name="esm-if", model_version="v1", task="generate", status="succeeded")
    db_session.add(run)
    db_session.flush()
    (item,) = add_run_inputs(db_session, run.id, [InputItem("1", ((kinds.STRUCTURE, structure.id),))])
    design = SequenceRow.new_derived("MKTAYIAKQR", run_id=run.id, input_item_id=item.id)
    db_session.add(design)
    db_session.flush()

    assert db_api.get(f"/api/sequences/{design.id}").json()["parents"] == [
        {"kind": "structure", "id": str(structure.id), "hid": structure.hid}
    ]


def test_get_structure_and_download_its_file(db_api, structure, pdb_1crn):
    meta = db_api.get(f"/api/structures/{structure.id}").json()
    download = db_api.get(f"/api/structures/{structure.id}/export", params={"format": "pdb"})

    assert meta == {
        "id": str(structure.id),
        "sequence_id": str(structure.sequence_id),
        "run_id": None,
        "format": "pdb",
        "storage_uri": structure.storage_uri,
        "metadata": {
            "pdb_id": "1CRN",
            "title": "water structure of a hydrophobic protein at atomic resolution. pentagon rings of water molecules in crystals of crambin",
            "method": "x-ray diffraction",
            "resolution": 1.5,
            "organism": "Crambe hispanica subsp. abyssinica",
        },
        "chains": [{"id": "A", "sequence": "TTCCPSIVARSNFNVCRLPGTPEAICATYTGCIIIPGATCPGDYAN", "is_protein": True}],
    }
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("chemical/x-pdb")
    assert download.text == pdb_1crn


def test_get_structure_without_its_file_still_answers(db_api, structure):
    db_api.storage.delete(structure.storage_uri)
    meta = db_api.get(f"/api/structures/{structure.id}").json()
    assert (meta["metadata"], meta["chains"]) == (None, None)


def test_structure_export_errors(db_api, structure):
    assert db_api.get(f"/api/structures/{structure.id}/export", params={"format": "cif"}).status_code == 400
    db_api.storage.delete(structure.storage_uri)
    assert db_api.get(f"/api/structures/{structure.id}/export").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/api/sequences/00000000-0000-0000-0000-000000000000",
        "/api/structures/00000000-0000-0000-0000-000000000000",
        "/api/structures/00000000-0000-0000-0000-000000000000/export",
    ],
)
def test_unknown_ids_are_404(db_api, path):
    assert db_api.get(path).status_code == 404


def test_get_structure_without_a_linked_sequence(db_api, db_session, pdb_1crn):
    uri = db_api.storage.put("structures/unlinked.pdb", pdb_1crn.encode(), "chemical/x-pdb")
    structure = Structure(storage_uri=uri, format="pdb")  # imported: no sequence (review)
    db_session.add(structure)
    db_session.flush()

    meta = db_api.get(f"/api/structures/{structure.id}").json()

    assert meta["sequence_id"] is None
    assert [c["id"] for c in meta["chains"]] == ["A"]
