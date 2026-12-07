"""Tests for browse + SQL console endpoints, via TestClient on real Postgres.

Every test runs in the shared rolled-back `db_session`; the
console's READ ONLY mode is transaction-local, so it ends with the test.
"""

import pytest

from protops_catalog import query
from protops_db import kinds
from protops_db.models import Run, SequenceRow
from protops_db.runs import InputItem, add_run_inputs

pytestmark = pytest.mark.integration


@pytest.fixture
def five_sequences(db_session):
    rows = [SequenceRow.new_reference(f"MKT{i}", source="test") for i in range(5)]
    db_session.add_all(rows)
    db_session.flush()
    return rows


def test_list_tables_shows_schema_tables_but_not_alembic(db_api):
    tables = db_api.get("/api/tables").json()["tables"]

    names = {t["name"] for t in tables}
    assert names == {"sequences", "structures", "runs", "scores", "run_inputs", "run_input_parts",
                     "run_shards", "compute_hosts", "compute_leases", "runners", "runner_claims"}  # the workload tables
    assert all(t["schema"] == "public" for t in tables)
    sequences = next(t for t in tables if t["name"] == "sequences")
    assert {"id", "sequence", "source", "organism", "annotations", "run_id", "input_item_id"} <= set(sequences["columns"])


def test_rows_are_paginated_in_primary_key_order(db_api, five_sequences):
    first = db_api.get("/api/tables/public/sequences/rows", params={"limit": 2, "offset": 0, "ids": "show"}).json()
    rest = db_api.get("/api/tables/public/sequences/rows", params={"limit": 10, "offset": 2, "ids": "show"}).json()

    assert first["total"] == 5
    assert (first["limit"], first["offset"]) == (2, 0)
    assert len(first["rows"]) == 2
    assert len(rest["rows"]) == 3
    id_col = first["columns"].index("id")
    ids = [r[id_col] for r in first["rows"] + rest["rows"]]
    assert ids == sorted(str(r.id) for r in five_sequences)


@pytest.mark.parametrize(
    "path",
    ["/api/tables/public/nope/rows", "/api/tables/public/alembic_version/rows", "/api/tables/pg_catalog/pg_authid/rows"],
)
def test_rows_of_unexposed_table_is_404(db_api, path):
    assert db_api.get(path).status_code == 404


def test_rows_page_size_is_bounded(db_api):
    assert db_api.get("/api/tables/public/sequences/rows", params={"limit": 5000}).status_code == 422


def test_valid_select_succeeds(db_api, five_sequences):
    response = db_api.post("/api/query", json={"sql": "SELECT source, count(*) AS n FROM sequences GROUP BY source"})

    assert response.status_code == 200
    assert response.json() == {"columns": ["source", "n"], "rows": [["test", 5]], "row_count": 1, "truncated": False}


def test_distinct_on_annotations_works(db_api, five_sequences):
    # jsonb has an equality operator; plain json would fail here
    response = db_api.post("/api/query", json={"sql": "SELECT DISTINCT annotations FROM sequences"})
    assert response.status_code == 200


def test_literal_colons_and_percents_are_passed_through(db_api):
    body = db_api.post("/api/query", json={"sql": "SELECT ':name' AS a, 'x%y' LIKE '%y' AS b"}).json()
    assert body["rows"] == [[":name", True]]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM sequences",
        "SELECT 1; DROP TABLE sequences",
        "WITH d AS (DELETE FROM sequences RETURNING id) SELECT * FROM d",  # caught by READ ONLY
        "SELECT no_such_column FROM sequences",
    ],
)
def test_non_select_or_writing_statement_is_rejected(db_api, five_sequences, db_session, sql):
    response = db_api.post("/api/query", json={"sql": sql})

    assert response.status_code == 400
    assert response.json()["detail"]


def test_query_over_row_cap_is_truncated(db_api, monkeypatch):
    monkeypatch.setattr(query, "ROW_CAP", 3)

    body = db_api.post("/api/query", json={"sql": "SELECT generate_series(1, 10) AS n"}).json()

    assert body["rows"] == [[1], [2], [3]]
    assert body["row_count"] == 3
    assert body["truncated"] is True


def test_slow_query_hits_statement_timeout(db_api, monkeypatch):
    monkeypatch.setattr(query, "STATEMENT_TIMEOUT_MS", 100)

    response = db_api.post("/api/query", json={"sql": "SELECT pg_sleep(2)"})

    assert response.status_code == 400
    assert "statement timeout" in response.json()["detail"]


def _row(page: dict, index: int = 0) -> dict:
    return dict(zip(page["columns"], page["rows"][index]))


@pytest.mark.parametrize("name", ["sequences", "structures", "runs", "scores", "run_inputs", "run_input_parts"])
def test_every_table_starts_with_human_ids_and_ends_with_uuids(db_api, name):
    # the display order, on the real schema
    tables = {t["name"]: t["columns"] for t in db_api.get("/api/tables").json()["tables"]}
    columns = db_api.get(f"/api/tables/public/{name}/rows", params={"ids": "show"}).json()["columns"]

    assert columns == tables[name]
    assert columns[0] in ("hid", "run_hid", "input_hid")
    # a by-name smoke check on the real schema; columns.py decides by type (test_columns.py covers that)
    uuid_columns = [c for c in columns if c == "id" or (c.endswith("_id") and c != "item_id") or c.endswith("_refs") or c == "reproduced_from"]
    assert columns[-len(uuid_columns):] == uuid_columns


def test_fk_hids_show_the_referenced_rows_human_id(db_api, db_session):
    run = Run(model_name="mock", model_version="0.1", task="generate", status="succeeded")
    imported = SequenceRow.new_reference("MKT", source="test")
    db_session.add_all([run, imported])
    db_session.flush()
    (item,) = add_run_inputs(db_session, run.id, [InputItem("1", ((kinds.SEQUENCE, imported.id),))])
    generated = SequenceRow.new_derived("MKV", run_id=run.id, input_item_id=item.id)
    db_session.add(generated)
    db_session.flush()

    page = db_api.get("/api/tables/public/sequences/rows", params={"ids": "show"}).json()
    rows = {r["id"]: r for r in (_row(page, i) for i in range(len(page["rows"])))}

    assert rows[str(generated.id)]["run_hid"] == f"RUN-{run.handle}"
    assert rows[str(generated.id)]["input_item_hid"] == item.hid  # IPT-n: the input it came from
    assert rows[str(imported.id)]["run_hid"] is None
    assert page["total"] == 2
