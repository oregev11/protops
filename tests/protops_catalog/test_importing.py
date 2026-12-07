"""Importing sequence files: suffix → format, and the shared `import_sequences`."""

import io

import pytest
from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqRecord import SeqRecord
from sqlalchemy import func, select

from protops_catalog.formats import InvalidFileError
from protops_catalog.importing import format_for, import_sequences
from protops_db.models import SequenceRow


def nucleotide_genbank() -> str:
    """A GenBank file holding a DNA record, like an NCBI *nucleotide* download."""
    out = io.StringIO()
    SeqIO.write(SeqRecord(Seq("ATGGTGCTGTCT"), id="NM_000517.6", annotations={"molecule_type": "DNA"}), out, "genbank")
    return out.getvalue()


@pytest.mark.parametrize("filename, fmt", [
    ("a.fasta", "fasta"), ("a.fa", "fasta"), ("A.FAA", "fasta"),
    ("NP_000508.gp", "genbank"), ("x.gb", "genbank"), ("x.gbk", "genbank"), ("x.gpff", "genbank"),
    ("x.genbank", "genbank"), ("dir.v2/seqs.csv", "csv"),
])
def test_format_for_reads_the_suffix(filename, fmt):
    assert format_for(filename) == fmt


@pytest.mark.parametrize("filename", ["notes.txt", "noext", "target.pdb"])
def test_format_for_names_the_suffix_it_cannot_place(filename):
    with pytest.raises(ValueError, match="can't tell the format"):
        format_for(filename)


def test_a_nucleotide_record_is_refused_before_touching_the_db():
    with pytest.raises(InvalidFileError, match="NM_000517.6 is a DNA record; protops stores protein"):
        import_sequences(None, nucleotide_genbank(), "genbank")  # no session needed: it never gets that far


@pytest.mark.integration
def test_genpept_import_keeps_organism_and_features(db_session, genbank_np_000508):
    (row,) = import_sequences(db_session, genbank_np_000508, "genbank")

    assert row.id is not None and row.handle is not None  # flushed: SEQ-n exists before the caller commits
    assert (row.source, row.organism, len(row.sequence)) == ("genbank", "Homo sapiens", 142)
    assert row.annotations["molecule_type"] == "protein"
    assert {f["type"] for f in row.annotations["features"]} >= {"source", "Protein", "CDS"}
    assert row.is_reference


@pytest.mark.integration
def test_fasta_import_adds_every_record(db_session, fasta_two_records):
    rows = import_sequences(db_session, fasta_two_records, "fasta")

    assert [row.annotations["id"] for row in rows] == ["sp|P69905|HBA_HUMAN", "crambin"]


@pytest.mark.integration
def test_api_refuses_a_nucleotide_upload_and_keeps_nothing(db_api, db_session):
    before = db_session.scalar(select(func.count()).select_from(SequenceRow))

    response = db_api.post("/api/sequences/import", params={"format": "genbank"},
                           files={"file": ("NM_000517.gb", nucleotide_genbank().encode())})

    assert response.status_code == 422
    assert "DNA record" in response.json()["detail"]
    assert db_session.scalar(select(func.count()).select_from(SequenceRow)) == before


@pytest.mark.integration
def test_api_upload_items_carry_their_handle(db_api, genbank_np_000508):
    response = db_api.post("/api/sequences/import", params={"format": "genbank"},
                           files={"file": ("NP_000508.gp", genbank_np_000508.encode())})

    (item,) = response.json()["items"]
    assert item["hid"].startswith("SEQ-") and item["organism"] == "Homo sapiens"
