"""Tests for catalog table filters: `parse_filters` (unit), then the API on real Postgres."""

import csv
import io

import pytest

from protops_catalog import query
from protops_catalog.query import FilterRejectedError, parse_filters
from protops_db.models import Run, Score, SequenceRow

ROWS = "/api/tables/public/{}/rows"


# ---------- parse_filters (no DB) ----------


def test_parse_filters_splits_on_the_first_colon_only():
    assert parse_filters(["status:failed", "created_at:2026-10-04 12:00:00+00"]) == {
        "status": "failed", "created_at": "2026-10-04 12:00:00+00",
    }


def test_parse_filters_reads_a_bare_column_as_null_and_a_trailing_colon_as_empty():
    assert parse_filters(["run_hid", "source:"]) == {"run_hid": None, "source": ""}


def test_parse_filters_rejects_a_missing_column():
    with pytest.raises(FilterRejectedError):
        parse_filters([":failed"])


# ---------- API (real Postgres) ----------


@pytest.fixture
def catalog(db_session):
    """Two references (uniprot, pdb), one derived child of the first from a run, and a score of the child."""
    run = Run(model_name="mock", model_version="0.1", task="generate", status="succeeded")
    uniprot = SequenceRow.new_reference("MKT", source="uniprot")
    pdb = SequenceRow.new_reference("MKV", source="pdb")
    db_session.add_all([run, uniprot, pdb])
    db_session.flush()
    child = SequenceRow.new_derived("MKA", run_id=run.id)
    db_session.add(child)
    db_session.flush()
    db_session.add(Score(run_id=run.id, sequence_id=child.id, metric="loglik", value=-1.5))
    db_session.flush()
    return {"run": run, "uniprot": uniprot, "pdb": pdb, "child": child}


def _get(db_api, table: str, *filters: str, **params) -> dict:
    """Rows with the machine ids shown (`ids=show`): these tests identify rows by uuid."""
    response = db_api.get(ROWS.format(table), params={"filter": list(filters), "ids": "show", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _column(page: dict, name: str) -> list:
    i = page["columns"].index(name)
    return [r[i] for r in page["rows"]]



@pytest.mark.integration
def test_an_equality_filter_keeps_only_matching_rows_and_counts_them(db_api, catalog):
    page = _get(db_api, "sequences", "source:pdb")

    assert _column(page, "sequence") == ["MKV"]
    assert page["total"] == 1


@pytest.mark.integration
def test_a_bare_column_filters_on_null(db_api, catalog):
    page = _get(db_api, "sequences", "run_hid")  # imported sequences: no run made them

    assert sorted(_column(page, "sequence")) == ["MKT", "MKV"]


@pytest.mark.integration
def test_joined_hid_columns_are_filterable(db_api, catalog):
    run_hid = f"RUN-{catalog['run'].handle}"

    page = _get(db_api, "scores", f"run_hid:{run_hid}")

    assert _column(page, "sequence_hid") == [f"SEQ-{catalog['child'].handle}"]


@pytest.mark.integration
def test_filters_combine_with_and(db_api, catalog):
    run_hid = f"RUN-{catalog['run'].handle}"

    assert _get(db_api, "sequences", "source:uniprot", f"run_hid:{run_hid}")["total"] == 0
    assert _get(db_api, "sequences", "source:uniprot", "run_hid")["total"] == 1


@pytest.mark.integration
def test_non_text_columns_are_matched_as_text(db_api, catalog):
    assert _get(db_api, "scores", "value:-1.5")["total"] == 1
    assert _get(db_api, "sequences", f"id:{catalog['pdb'].id}")["total"] == 1


@pytest.mark.integration
def test_filtered_rows_page_in_key_order(db_api, catalog):
    first = _get(db_api, "sequences", "run_hid", limit=1, offset=0)
    second = _get(db_api, "sequences", "run_hid", limit=1, offset=1)

    assert first["total"] == second["total"] == 2
    assert _column(first, "id") + _column(second, "id") == sorted(str(catalog[k].id) for k in ("uniprot", "pdb"))


@pytest.mark.integration
def test_rows_list_the_filterable_columns_without_json_or_arrays(db_api, catalog):
    filterable = _get(db_api, "runs")["filterable"]

    assert {"hid", "status", "id"} <= set(filterable)
    assert not {"params", "prep"} & set(filterable)  # JSON columns have no single value to pick


@pytest.mark.integration
def test_values_are_distinct_in_column_order_and_narrowed_by_other_filters(db_api, catalog):
    url = "/api/tables/public/sequences/columns/source/values"

    everything = db_api.get(url).json()
    derived_only = db_api.get(url, params={"filter": f"run_hid:RUN-{catalog['run'].handle}"}).json()

    assert everything == {"values": ["pdb", "uniprot", None], "truncated": False}
    assert derived_only == {"values": [None], "truncated": False}


@pytest.mark.integration
def test_values_ignore_the_columns_own_filter(db_api, catalog):
    body = db_api.get("/api/tables/public/sequences/columns/source/values", params={"filter": "source:pdb"}).json()

    assert body["values"] == ["pdb", "uniprot", None]


@pytest.mark.integration
def test_values_are_capped(db_api, catalog, monkeypatch):
    monkeypatch.setattr(query, "VALUES_CAP", 2)

    body = db_api.get("/api/tables/public/sequences/columns/sequence/values").json()

    assert body == {"values": ["MKA", "MKT"], "truncated": True}


@pytest.mark.integration
def test_export_honours_filters(db_api, catalog):
    text = db_api.get("/api/tables/public/sequences/export.csv", params={"filter": "source:pdb"}).text
    rows = list(csv.DictReader(io.StringIO(text)))

    assert [r["sequence"] for r in rows] == ["MKV"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("path", "filter_", "detail"),
    [
        (ROWS.format("runs"), "params:{}", "can't be filtered"),
        (ROWS.format("runs"), "nope:1", "doesn't exist"),
        (ROWS.format("runs"), ":1", "has no column"),
        ("/api/tables/public/runs/export.csv", "prep:x", "can't be filtered"),
        ("/api/tables/public/runs/columns/params/values", None, "can't be filtered"),
        ("/api/tables/public/runs/columns/nope/values", None, "doesn't exist"),
    ],
)
def test_bad_filters_are_400_with_a_clear_message(db_api, path, filter_, detail):
    response = db_api.get(path, params={"filter": filter_} if filter_ else {})

    assert response.status_code == 400
    assert detail in response.json()["detail"]


@pytest.mark.integration
def test_values_of_an_unexposed_table_is_404(db_api):
    assert db_api.get("/api/tables/public/alembic_version/columns/version_num/values").status_code == 404
