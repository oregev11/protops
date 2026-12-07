"""Tests for CSV import and CSV/TSV export endpoints, on real Postgres."""

import csv
import io

import pytest

from protops_catalog import query
from protops_db.models import SequenceRow

pytestmark = pytest.mark.integration


@pytest.fixture
def two_sequences(db_session):
    rows = [
        SequenceRow.new_reference("MKT", source="uniprot", organism="Homo sapiens", annotations={"accession": "P69905"}),
        SequenceRow.new_reference("MKV", source="csv"),
    ]
    db_session.add_all(rows)
    db_session.flush()
    return sorted(rows, key=lambda r: str(r.id))


def _parse(text, delimiter=","):
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def test_csv_upload_maps_known_and_unknown_columns(db_api, db_session):
    upload = "sequence,source,organism,accession,lab\nMKT,uniprot,Homo sapiens,P69905,bench-3\n"

    response = db_api.post("/api/sequences/import", params={"format": "csv"}, files={"file": ("s.csv", upload.encode())})

    assert response.status_code == 201
    (item,) = response.json()["items"]
    row = db_session.get(SequenceRow, item["item_id"])
    assert (row.sequence, row.source, row.organism) == ("MKT", "uniprot", "Homo sapiens")
    assert row.annotations == {"accession": "P69905", "lab": "bench-3"}


def test_sequences_table_export_imports_back(db_api, db_session, two_sequences):
    exported = db_api.get("/api/tables/public/sequences/export.csv").text

    response = db_api.post("/api/sequences/import", params={"format": "csv"}, files={"file": ("s.csv", exported.encode())})

    assert response.status_code == 201
    imported = [db_session.get(SequenceRow, item["item_id"]) for item in response.json()["items"]]
    assert [(r.sequence, r.source, r.organism, r.annotations) for r in imported] == [
        (s.sequence, s.source, s.organism, s.annotations) for s in two_sequences
    ]
    assert {r.id for r in imported}.isdisjoint(s.id for s in two_sequences)


def test_export_csv_of_sequences_table(db_api, two_sequences):
    response = db_api.get("/api/tables/public/sequences/export.csv", params={"ids": "show"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'filename="sequences.csv"' in response.headers["content-disposition"]
    header, *rows = _parse(response.text)
    assert {"id", "sequence", "source", "organism", "annotations"} <= set(header)
    col = {name: header.index(name) for name in header}
    assert [r[col["id"]] for r in rows] == [str(s.id) for s in two_sequences]  # PK order
    uniprot = next(r for r in rows if r[col["source"]] == "uniprot")
    assert uniprot[col["annotations"]] == '{"accession": "P69905"}'
    assert uniprot[col["run_id"]] == ""  # NULL → empty cell


def test_export_csv_of_sql_console_query(db_api, two_sequences):
    sql = "SELECT sequence, source FROM sequences ORDER BY sequence"

    response = db_api.post("/api/query/export.csv", json={"sql": sql})

    assert response.status_code == 200
    assert _parse(response.text) == [["sequence", "source"], ["MKT", "uniprot"], ["MKV", "csv"]]
    assert response.headers["x-truncated"] == "false"


def test_tsv_export_is_csv_with_tabs(db_api, two_sequences):
    for path, kwargs in [
        ("/api/tables/public/sequences/export", {}),
        ("/api/query/export", {"json": {"sql": "SELECT sequence, source FROM sequences ORDER BY sequence"}}),
    ]:
        method = db_api.post if "json" in kwargs else db_api.get
        as_csv = method(f"{path}.csv", **kwargs)
        as_tsv = method(f"{path}.tsv", **kwargs)

        assert as_tsv.headers["content-type"].startswith("text/tab-separated-values")
        assert _parse(as_tsv.text, "\t") == _parse(as_csv.text)


def test_query_export_keeps_console_guardrails(db_api, monkeypatch):
    monkeypatch.setattr(query, "ROW_CAP", 2)

    capped = db_api.post("/api/query/export.csv", json={"sql": "SELECT generate_series(1, 5) AS n"})
    rejected = db_api.post("/api/query/export.csv", json={"sql": "DELETE FROM sequences"})

    assert _parse(capped.text) == [["n"], ["1"], ["2"]]
    assert capped.headers["x-truncated"] == "true"
    assert rejected.status_code == 400


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/tables/public/sequences/export.xlsx"),
        ("get", "/api/tables/public/nope/export.csv"),
        ("post", "/api/query/export.json"),
    ],
)
def test_unknown_export_format_or_table_is_404(db_api, method, path):
    response = getattr(db_api, method)(path, json={"sql": "SELECT 1"}) if method == "post" else db_api.get(path)
    assert response.status_code == 404
