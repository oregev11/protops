"""Unit tests for the FASTA format."""

import pytest

from protops_catalog.formats import InvalidFileError, get_format
from protops_core.sequence import SequenceRecord

fasta = get_format("fasta")


def test_parse_splits_header_into_id_and_description(fasta_two_records):
    first, second = fasta.parse(fasta_two_records)

    assert first.item_id is None
    assert first.source == "fasta"
    assert first.sequence.startswith("MVLSPADKTN")
    assert first.annotations == {
        "id": "sp|P69905|HBA_HUMAN",
        "description": "Hemoglobin subunit alpha OS=Homo sapiens",
    }
    assert second.annotations == {"id": "crambin"}
    assert second.sequence == "TTCCPSIVARSNFNVCRLPGTPEAICATYTGCIIIPGATCPGDYAN"


def test_write_reproduces_original_headers(fasta_two_records):
    written = fasta.write(fasta.parse(fasta_two_records))

    headers = [line for line in written.splitlines() if line.startswith(">")]
    assert headers == [">sp|P69905|HBA_HUMAN Hemoglobin subunit alpha OS=Homo sapiens", ">crambin"]
    assert fasta.parse(written) == fasta.parse(fasta_two_records)


def test_write_falls_back_to_accession_then_item_id():
    uniprot = SequenceRecord(item_id="row-1", sequence="MKT", annotations={"accession": "P69905"})
    bare = SequenceRecord(item_id="row-2", sequence="MKV")

    written = fasta.write([uniprot, bare])

    assert [line for line in written.splitlines() if line.startswith(">")] == [">P69905", ">row-2"]


@pytest.mark.parametrize("text", ["", "not a fasta file\n", ">empty\n"])
def test_parse_without_usable_records_raises(text):
    with pytest.raises(InvalidFileError):
        fasta.parse(text)


def test_parse_error_message_is_one_line():
    with pytest.raises(InvalidFileError) as excinfo:
        fasta.parse("# a README\n>a\nMKT\n")
    assert "\n" not in str(excinfo.value)
