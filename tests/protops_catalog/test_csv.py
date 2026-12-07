"""Unit tests for CSV import/export and the shared delimited writer."""

import csv
import dataclasses
import io

import pytest

from protops_catalog.formats import InvalidFileError, get_format
from protops_catalog.formats.delimited import CSV_COLUMNS, write_delimited
from protops_core.sequence import SequenceRecord

csv_format = get_format("csv")

UPLOAD = """\
sequence,source,organism,accession,note
MKT,uniprot,Homo sapiens,P69905,
MKV,,,,designed by hand
"""


def test_parse_maps_known_columns_and_folds_unknown_into_annotations():
    first, second = csv_format.parse(UPLOAD)

    assert first == SequenceRecord(
        item_id=None, sequence="MKT", source="uniprot", organism="Homo sapiens", annotations={"accession": "P69905"}
    )
    # empty source falls back to "csv"; empty cells are dropped
    assert second == SequenceRecord(
        item_id=None, sequence="MKV", source="csv", organism=None, annotations={"note": "designed by hand"}
    )


@pytest.mark.parametrize(
    "text",
    ["", "source,organism\nuniprot,Homo sapiens\n", "sequence\n", "sequence,source\n,uniprot\n", "sequence\nMKT,extra\n"],
)
def test_parse_invalid_csv_raises(text):
    with pytest.raises(InvalidFileError):
        csv_format.parse(text)


def test_csv_columns_are_sequence_record_fields():
    assert set(CSV_COLUMNS) <= {f.name for f in dataclasses.fields(SequenceRecord)}


def test_parse_ignores_server_columns_and_reads_annotations_json():
    text = 'id,parent_id,run_id,sequence,annotations,lab\nabc,,,MKT,"{""accession"": ""P69905""}",bench-3\n'

    (record,) = csv_format.parse(text)

    assert record == SequenceRecord(
        item_id=None, sequence="MKT", source="csv", annotations={"accession": "P69905", "lab": "bench-3"}
    )


@pytest.mark.parametrize("cell", ["not json", '"[1, 2]"'])
def test_parse_rejects_annotations_that_are_not_a_json_object(cell):
    with pytest.raises(InvalidFileError, match="annotations"):
        csv_format.parse(f"sequence,annotations\nMKT,{cell}\n")


def test_write_then_parse_round_trips():
    records = csv_format.parse(UPLOAD)
    assert csv_format.parse(csv_format.write(records)) == records


def test_write_delimited_serializes_none_and_json_cells():
    text = write_delimited(["a", "b", "c"], [[1, None, {"k": [1, 2]}]])
    assert list(csv.reader(io.StringIO(text))) == [["a", "b", "c"], ["1", "", '{"k": [1, 2]}']]


def test_tsv_is_the_csv_writer_with_a_tab_delimiter():
    columns, rows = ["id", "note"], [[1, "has, comma"], [2, "has\ttab"]]

    tsv = write_delimited(columns, rows, "\t")

    assert tsv.splitlines()[0] == "id\tnote"
    assert list(csv.reader(io.StringIO(tsv), delimiter="\t")) == list(
        csv.reader(io.StringIO(write_delimited(columns, rows)))
    )
