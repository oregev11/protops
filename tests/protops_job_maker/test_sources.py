"""protops-job-maker sources: one slot value → catalog ids.
Real Postgres for the catalog rows, local storage for PDB files."""

import uuid
from pathlib import Path

import pytest

from protops_db.handles import format_handle
from protops_db.models import Run, SequenceRow, Structure
from protops_job_maker.inputs import InputError
from protops_job_maker.sources import resolve_sequences, resolve_structures
from protops_storage.local import LocalStorage

pytestmark = pytest.mark.integration

PDB_1CRN = (Path(__file__).parents[1] / "protops_catalog/fixtures/pdb_1CRN.pdb").read_text()


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(str(tmp_path / "storage"))


@pytest.fixture
def write(tmp_path):
    """Write a file under tmp_path and return its path as the CLI would pass it."""
    def _write(name: str, text: str) -> str:
        path = tmp_path / name
        path.write_text(text)
        return str(path)
    return _write


@pytest.fixture
def catalog(db_session):
    """One sequence, one structure, and a run that generated two of each."""
    run = Run(model_name="m", model_version="1", task="generate", params={})
    sequence = SequenceRow(sequence="MKTAYIAK")
    structure = Structure(storage_uri="file:///x.pdb", format="pdb")
    outputs = [SequenceRow(sequence="GGS", run=run), SequenceRow(sequence="GGT", run=run),
               Structure(storage_uri="file:///a.pdb", format="pdb", run=run),
               Structure(storage_uri="file:///b.pdb", format="pdb", run=run)]
    db_session.add_all([run, sequence, structure, *outputs])
    db_session.flush()
    return dict(run=run, sequence=sequence, structure=structure, outputs=outputs)


# --- sequences slot -----------------------------------------------------------------


def test_sequence_handle_and_uuid_resolve_to_the_same_row(db_session, storage, catalog):
    sequence = catalog["sequence"]
    assert resolve_sequences(db_session, storage, format_handle(sequence)) == [sequence.id]
    assert resolve_sequences(db_session, storage, str(sequence.id)) == [sequence.id]


def test_inline_residues_are_imported_as_one_new_sequence(db_session, storage):
    [sequence_id] = resolve_sequences(db_session, storage, "seq:mktayiak")
    row = db_session.get(SequenceRow, sequence_id)
    assert (row.sequence, row.source) == ("MKTAYIAK", "inline")


def test_fasta_file_imports_every_record_in_order(db_session, storage, write):
    ids = resolve_sequences(db_session, storage, write("in.fasta", ">a\nMKTAYIAK\n>b\nGGGGSS\n"))
    assert [db_session.get(SequenceRow, i).sequence for i in ids] == ["MKTAYIAK", "GGGGSS"]


def test_ids_file_mixes_handles_and_uuids_and_skips_blanks_and_comments(db_session, storage, catalog, write):
    sequence, output = catalog["sequence"], catalog["outputs"][0]
    path = write("ids.txt", f"# picked in the SQL console\n{format_handle(sequence)}\n\n{output.id}\n")
    assert resolve_sequences(db_session, storage, path) == [sequence.id, output.id]


def test_run_handle_gives_the_sequences_that_run_generated(db_session, storage, catalog):
    ids = resolve_sequences(db_session, storage, format_handle(catalog["run"]))
    assert ids == [row.id for row in catalog["outputs"][:2]]


# --- structures slot ----------------------------------------------------------------


def test_structure_handle_and_uuid_resolve_to_the_same_row(db_session, storage, catalog):
    structure = catalog["structure"]
    assert resolve_structures(db_session, storage, format_handle(structure)) == [structure.id]
    assert resolve_structures(db_session, storage, str(structure.id)) == [structure.id]


def test_pdb_file_is_imported_unlinked_into_storage(db_session, storage, write):
    [structure_id] = resolve_structures(db_session, storage, write("target.pdb", PDB_1CRN))
    row = db_session.get(Structure, structure_id)
    assert row.sequence_id is None
    assert storage.get(row.storage_uri).decode() == PDB_1CRN


def test_structure_ids_file_and_run_handle(db_session, storage, catalog, write):
    structure = catalog["structure"]
    assert resolve_structures(db_session, storage, write("ids.txt", format_handle(structure))) == [structure.id]
    assert resolve_structures(db_session, storage, format_handle(catalog["run"])) == [
        row.id for row in catalog["outputs"][2:]
    ]


# --- rejected values ----------------------------------------------------------------


@pytest.mark.parametrize("value, match", [
    ("seq:MKTAY", "go in --sequences"),
    ("in.fasta", "go in --sequences"),
    ("banana", "not a recognised input"),
    (str(uuid.uuid4()), "not a cataloged structure"),
    ("STR-999999", "no structure STR-999999"),
    ("missing.pdb", "file not found"),
])
def test_structures_slot_rejects(db_session, storage, value, match):
    with pytest.raises(InputError, match=match):
        resolve_structures(db_session, storage, value)


@pytest.mark.parametrize("value, match", [
    ("target.pdb", "goes in --structures"),
    ("seq:MK1", "residue letters only"),
    ("seq:", "residue letters only"),
    ("banana", "not a recognised input"),
    ("missing.fasta", "file not found"),
])
def test_sequences_slot_rejects(db_session, storage, value, match):
    with pytest.raises(InputError, match=match):
        resolve_sequences(db_session, storage, value)


def test_handle_of_the_wrong_kind_is_named_in_the_error(db_session, storage, catalog):
    structure_handle = format_handle(catalog["structure"])
    with pytest.raises(InputError, match=f"{structure_handle} is a structure, not a sequence"):
        resolve_sequences(db_session, storage, structure_handle)


def test_a_structure_uuid_is_not_accepted_as_a_sequence(db_session, storage, catalog):
    with pytest.raises(InputError, match="not a cataloged sequence"):
        resolve_sequences(db_session, storage, str(catalog["structure"].id))


def test_run_with_no_outputs_of_that_kind_is_rejected(db_session, storage):
    run = Run(model_name="m", model_version="1", task="score", params={})
    db_session.add(run)
    db_session.flush()
    with pytest.raises(InputError, match="produced no sequences"):
        resolve_sequences(db_session, storage, format_handle(run))


@pytest.mark.parametrize("text, match", [
    ("", "no ids in file"),
    ("# only a comment\n", "no ids in file"),
    ("SEQ-1\nbanana\n", "'banana' is not a handle or uuid"),
    ("RUN-1\n", "passed as the slot value RUN-<n>"),
])
def test_bad_ids_files_are_rejected(db_session, storage, write, text, match):
    with pytest.raises(InputError, match=match):
        resolve_sequences(db_session, storage, write("ids.txt", text))


def test_bad_fasta_content_is_an_input_error(db_session, storage, write):
    with pytest.raises(InputError, match="FASTA"):
        resolve_sequences(db_session, storage, write("empty.fasta", "not fasta at all"))


def test_bad_pdb_content_is_an_input_error(db_session, storage, write):
    with pytest.raises(InputError, match="no chains"):
        resolve_structures(db_session, storage, write("bad.pdb", "HEADER nothing here\n"))
