"""Unit tests for the GenBank format, against a real GenPept record."""

import pytest

from protops_catalog.formats import InvalidFileError, get_format
from protops_core.sequence import SequenceRecord

genbank = get_format("genbank")


def test_parse_maps_record_and_feature_table(genbank_np_000508):
    (record,) = genbank.parse(genbank_np_000508)

    assert record.item_id is None
    assert record.source == "genbank"
    assert record.organism == "Homo sapiens"
    assert len(record.sequence) == 142
    annotations = record.annotations
    assert annotations["id"] == "NP_000508.1"
    assert annotations["name"] == "NP_000508"
    assert annotations["description"] == "hemoglobin subunit alpha [Homo sapiens]"
    assert annotations["molecule_type"] == "protein"
    assert annotations["accessions"] == ["NP_000508"]
    assert len(annotations["features"]) == 43
    protein = next(f for f in annotations["features"] if f["type"] == "Protein")
    assert protein["start"] == 0
    assert protein["end"] == 142
    assert protein["qualifiers"]["product"] == ["hemoglobin subunit alpha"]


def test_round_trip_preserves_sequence_organism_and_features(genbank_np_000508):
    (original,) = genbank.parse(genbank_np_000508)

    (reparsed,) = genbank.parse(genbank.write([original]))

    assert reparsed.sequence == original.sequence
    assert reparsed.organism == original.organism
    assert reparsed.annotations["id"] == original.annotations["id"]
    assert reparsed.annotations["features"] == original.annotations["features"]


def test_write_a_non_genbank_record_as_protein():
    record = SequenceRecord(
        item_id="row-1", sequence="MKT", source="uniprot", organism="Homo sapiens", annotations={"accession": "P69905"}
    )

    (reparsed,) = genbank.parse(genbank.write([record]))

    assert reparsed.sequence == "MKT"
    assert reparsed.organism == "Homo sapiens"
    assert reparsed.annotations["molecule_type"] == "protein"
    assert reparsed.annotations["name"] == "P69905"


@pytest.mark.parametrize("text", ["", ">fasta\nMKT\n", "LOCUS broken\n"])
def test_parse_invalid_content_raises(text):
    with pytest.raises(InvalidFileError):
        genbank.parse(text)
