"""protops-catalog end-to-end API suite.

FastAPI TestClient against the shared disposable Postgres, one
rolled-back transaction per test. Covers what the catalog must do
as a whole: import/export round-trips for every format (FASTA,
GenBank, CSV, PDB), browse/query, and the SQL console guardrails.
Per-feature edge cases live next to each feature (test_import_api.py,
test_file_import_api.py, test_browse_api.py, test_export_api.py,
test_detail_api.py).
"""

import csv
import io

import httpx
import pytest

from protops_catalog.api import get_http_client
from protops_catalog.formats import get_format

pytestmark = pytest.mark.integration


def upload(api, fmt, text, path="/api/sequences/import"):
    response = api.post(path, params={"format": fmt}, files={"file": (f"upload.{fmt}", text.encode())})
    assert response.status_code == 201, response.text
    return response.json()


def export(api, item_id, fmt):
    response = api.get(f"/api/sequences/{item_id}/export", params={"format": fmt})
    assert response.status_code == 200, response.text
    return response.text


def csv_upload() -> str:
    return (
        "sequence,source,organism,accession,lab\n"
        "MVLSPADKTNVKAAWGKVGAHAGEYGAEAL,uniprot,Homo sapiens,P69905,bench-3\n"
        "TTCCPSIVARSNFNVCRLPGTPEAICATYTGCIIIPGATCPGDYAN,pdb,,1CRN,\n"
    )


# ---------- round-trips: import → DB → export → parse ----------


@pytest.mark.parametrize("fmt", ["fasta", "genbank", "csv"])
def test_sequence_format_round_trip(db_api, fmt, fasta_two_records, genbank_np_000508):
    original = {"fasta": fasta_two_records, "genbank": genbank_np_000508, "csv": csv_upload()}[fmt]
    parser = get_format(fmt)

    items = upload(db_api, fmt, original)["items"]
    exported = [export(db_api, item["item_id"], fmt) for item in items]

    reparsed = [record for text in exported for record in parser.parse(text)]
    assert reparsed == parser.parse(original)


def test_pdb_upload_round_trip_is_byte_identical(db_api, db_session, pdb_1crn):
    body = upload(db_api, "pdb", pdb_1crn, path="/api/structures/import")

    downloaded = db_api.get(f"/api/structures/{body['structure_id']}/export", params={"format": "pdb"})

    assert downloaded.status_code == 200
    assert downloaded.text == pdb_1crn
    assert db_api.get(f"/api/structures/{body['structure_id']}").json()["sequence_id"] is None


def test_pdb_fetch_round_trip_is_byte_identical(db_api, mock_http, pdb_1crn):
    db_api.use(get_http_client, mock_http(lambda r: httpx.Response(200, text=pdb_1crn)))

    body = db_api.post("/api/structures/import", params={"source": "pdb", "id": "1CRN"}).json()

    assert db_api.get(f"/api/structures/{body['structure_id']}/export").text == pdb_1crn


def test_every_imported_sequence_exports_in_every_format(db_api, mock_http, uniprot_entry, genbank_np_000508):
    db_api.use(get_http_client, mock_http(lambda r: httpx.Response(200, json=uniprot_entry)))
    ids = [
        db_api.post("/api/sequences/import", params={"source": "uniprot", "accession": "P69905"}).json()["item_id"],
        upload(db_api, "genbank", genbank_np_000508)["items"][0]["item_id"],
        upload(db_api, "csv", csv_upload())["items"][0]["item_id"],
    ]

    for item_id in ids:
        sequence = db_api.get(f"/api/sequences/{item_id}").json()["sequence"]
        for fmt in ("fasta", "genbank", "csv"):
            (record,) = get_format(fmt).parse(export(db_api, item_id, fmt))
            assert record.sequence == sequence, (item_id, fmt)


# ---------- browse / query over imported data ----------


def test_imported_data_is_browsable_and_queryable(db_api, fasta_two_records, pdb_1crn):
    upload(db_api, "fasta", fasta_two_records)
    upload(db_api, "pdb", pdb_1crn, path="/api/structures/import")

    tables = {t["name"] for t in db_api.get("/api/tables").json()["tables"]}
    page = db_api.get("/api/tables/public/sequences/rows", params={"limit": 2}).json()
    rest = db_api.get("/api/tables/public/sequences/rows", params={"limit": 2, "offset": 2}).json()
    structures = db_api.get("/api/tables/public/structures/rows").json()
    counts = db_api.post(
        "/api/query", json={"sql": "SELECT source, count(*) AS n FROM sequences GROUP BY source ORDER BY source"}
    ).json()
    joined = db_api.post(
        "/api/query",
        json={"sql": "SELECT st.format, s.annotations->>'pdb_id' AS pdb_id FROM structures st JOIN sequences s ON s.id = st.sequence_id"},
    ).json()

    assert tables == {"sequences", "structures", "runs", "scores", "run_inputs", "run_input_parts",
                     "run_shards", "compute_hosts", "compute_leases", "runners", "runner_claims"}  # the workload tables
    assert page["total"] == 2  # the PDB adds a structure, not a sequence (review)
    assert len(page["rows"]) + len(rest["rows"]) == 2
    assert structures["total"] == 1
    assert counts["rows"] == [["fasta", 2]]
    assert joined["rows"] == []  # an imported structure isn't linked to a sequence


def test_table_and_query_exports_agree(db_api, fasta_two_records):
    upload(db_api, "fasta", fasta_two_records)

    table_csv = db_api.get("/api/tables/public/sequences/export.csv").text
    table = list(csv.reader(io.StringIO(table_csv)))
    # the same columns in the display order; FASTA imports have no run or input item, so their joined hids are null
    joined = {"parent_hid", "run_hid", "input_item_hid"}
    select_list = ", ".join(f"NULL AS {c}" if c in joined else c for c in table[0])
    query_tsv = db_api.post("/api/query/export.tsv", json={"sql": f"SELECT {select_list} FROM sequences ORDER BY id"}).text

    assert table == list(csv.reader(io.StringIO(query_tsv), delimiter="\t"))


# ---------- SQL console guardrails ----------


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("DELETE FROM sequences", "only SELECT or WITH"),
        ("UPDATE sequences SET source = 'x'", "only SELECT or WITH"),
        ("SELECT 1; COMMIT; DELETE FROM sequences", "exactly one statement"),
    ],
)
def test_console_allowlist_rejects_before_running(db_api, fasta_two_records, sql, reason):
    upload(db_api, "fasta", fasta_two_records)

    response = db_api.post("/api/query", json={"sql": sql})

    assert response.status_code == 400
    assert reason in response.json()["detail"]
    assert db_api.get("/api/tables/public/sequences/rows").json()["total"] == 2


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("WITH d AS (DELETE FROM sequences RETURNING id) SELECT * FROM d", "read-only transaction"),
        ("SELECT set_config('transaction_read_only', 'off', true)", "read-write mode"),
    ],
)
def test_console_read_only_transaction_blocks_writes_the_allowlist_lets_through(db_api, sql, reason):
    # These pass the SELECT/WITH allowlist; Postgres itself refuses them and
    # aborts the transaction, so nothing was written (and the shared test
    # transaction can't be queried again afterwards).
    response = db_api.post("/api/query", json={"sql": sql})

    assert response.status_code == 400
    assert reason in response.json()["detail"]


def test_console_row_cap_and_timeout(db_api, monkeypatch):
    from protops_catalog import query

    monkeypatch.setattr(query, "ROW_CAP", 5)
    monkeypatch.setattr(query, "STATEMENT_TIMEOUT_MS", 100)

    capped = db_api.post("/api/query", json={"sql": "SELECT generate_series(1, 50) AS n"}).json()
    slow = db_api.post("/api/query", json={"sql": "SELECT pg_sleep(1)"})

    assert (capped["row_count"], capped["truncated"]) == (5, True)
    assert slow.status_code == 400
    assert "statement timeout" in slow.json()["detail"]
