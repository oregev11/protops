"""Tests for file-upload import and export (PDB upload).

Acceptance tests run against the rolled-back `db_session`;
error paths run on `Guard`. Cross-format round-trips live in
test_api.py.
"""

import pytest

from protops_catalog.formats import get_format
from protops_db.models import SequenceRow


def upload(api, fmt, text, path="/api/sequences/import"):
    return api.post(path, params={"format": fmt}, files={"file": ("upload.txt", text.encode())})


@pytest.mark.integration
def test_fasta_upload_creates_rows(db_api, db_session, fasta_two_records):
    response = upload(db_api, "fasta", fasta_two_records)

    assert response.status_code == 201
    items = response.json()["items"]
    assert len(items) == 2
    rows = [db_session.get(SequenceRow, item["item_id"]) for item in items]
    assert [row.source for row in rows] == ["fasta", "fasta"]
    assert rows[0].sequence.startswith("MVLSPADKTN")
    assert rows[0].annotations == {
        "id": "sp|P69905|HBA_HUMAN",
        "description": "Hemoglobin subunit alpha OS=Homo sapiens",
    }
    assert rows[1].annotations == {"id": "crambin"}
    assert all(row.is_reference for row in rows)


@pytest.mark.integration
def test_genbank_upload_creates_row_with_feature_table_annotations(db_api, db_session, genbank_np_000508):
    response = upload(db_api, "genbank", genbank_np_000508)

    assert response.status_code == 201
    (item,) = response.json()["items"]
    row = db_session.get(SequenceRow, item["item_id"])
    assert row.source == "genbank"
    assert row.organism == "Homo sapiens"
    assert len(row.sequence) == 142
    assert len(row.annotations["features"]) == 43
    assert {f["type"] for f in row.annotations["features"]} >= {"source", "Protein", "Region", "Site", "CDS"}


@pytest.mark.integration
def test_uniprot_imported_row_exports_as_fasta_and_genbank(db_api, db_session):
    row = SequenceRow.new_reference("MKT", source="uniprot", organism="Homo sapiens", annotations={"accession": "P69905"})
    db_session.add(row)
    db_session.flush()

    fasta = db_api.get(f"/api/sequences/{row.id}/export", params={"format": "fasta"})
    genbank = db_api.get(f"/api/sequences/{row.id}/export", params={"format": "genbank"})

    assert fasta.text == ">P69905\nMKT\n"
    (parsed,) = get_format("genbank").parse(genbank.text)
    assert (parsed.sequence, parsed.organism) == ("MKT", "Homo sapiens")


@pytest.mark.parametrize("path", ["/api/sequences/import", "/api/structures/import"])
@pytest.mark.parametrize(
    ("params", "files", "expected"),
    [
        ({"format": "fasta", "source": "uniprot"}, None, 400),  # both modes
        ({}, None, 400),  # neither mode
        ({"format": "newick"}, {"file": ("x", b">a\nMKT\n")}, 400),  # unknown format
        ({"format": "{fmt}"}, None, 422),  # no file
        ({"format": "{fmt}"}, {"file": ("x", b"no records here\n")}, 422),  # unparseable
        ({"format": "{fmt}"}, {"file": ("x", b"\xff\xfe>a\n")}, 422),  # not UTF-8
    ],
)
def test_upload_request_errors(api, path, params, files, expected):
    fmt = "pdb" if "structures" in path else "fasta"
    params = {k: v.format(fmt=fmt) for k, v in params.items()}

    response = api.post(path, params=params, files=files)

    assert response.status_code == expected
    assert response.json()["detail"]


def test_upload_over_size_cap_is_413(api, monkeypatch):
    from protops_catalog import api as catalog_api

    monkeypatch.setattr(catalog_api, "MAX_UPLOAD_BYTES", 10)
    assert upload(api, "fasta", ">a\nMKTAYIAKQR\n").status_code == 413


@pytest.mark.parametrize(("fmt", "expected"), [("fasta", 404), ("newick", 400)])
def test_sequence_export_errors(api, fmt, expected):
    response = api.get("/api/sequences/00000000-0000-0000-0000-00000000abcd/export", params={"format": fmt})
    assert response.status_code == expected


@pytest.mark.integration
def test_a_pdb_upload_answers_with_the_structures_handle(db_api):   # the CLI prints it
    from pathlib import Path

    pdb = (Path(__file__).resolve().parents[1] / "protops_prep" / "fixtures" / "mixed.pdb").read_text()
    reply = upload(db_api, "pdb", pdb, path="/api/structures/import")
    assert reply.status_code == 201 and reply.json()["hid"].startswith("STR-")
