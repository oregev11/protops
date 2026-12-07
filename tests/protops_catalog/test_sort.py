"""Tests for sorting catalog tables: `parse_sort` (unit), then the API on real Postgres."""

import csv
import io

import pytest

from protops_catalog.query import SortRejectedError, parse_sort
from protops_db.models import Run, Score, SequenceRow

ROWS = "/api/tables/public/{}/rows"


# ---------- parse_sort (no DB) ----------


@pytest.mark.parametrize("raw, sort", [
    ("value", ("value", False)), ("-value", ("value", True)), (None, None), ("", None),
])
def test_parse_sort_reads_a_leading_minus_as_descending(raw, sort):
    assert parse_sort(raw) == sort


def test_parse_sort_rejects_a_bare_minus():
    with pytest.raises(SortRejectedError, match="sort needs a column"):
        parse_sort("-")


# ---------- API (real Postgres) ----------


@pytest.fixture
def scored(db_session):
    """One run with four scores: values chosen so numeric and text order differ, plus a tie."""
    run = Run(model_name="mock", model_version="0.1", task="score", status="succeeded")
    seqs = [SequenceRow.new_reference(s, source="test", organism=o)
            for s, o in [("MKT", "Homo sapiens"), ("MKV", None), ("MKA", "Bos taurus")]]
    db_session.add_all([run, *seqs])
    db_session.flush()
    for seq, value in zip(seqs, [-1.5, -10.0, 2.0]):
        db_session.add(Score(run_id=run.id, sequence_id=seq.id, metric="ll", value=value))
    db_session.add(Score(run_id=run.id, sequence_id=seqs[0].id, metric="ppl", value=2.0))  # ties with 2.0
    db_session.flush()
    return run


def _get(db_api, table: str, **params) -> dict:
    """Rows with the machine ids shown (`ids=show`): these tests identify rows by uuid."""
    response = db_api.get(ROWS.format(table), params={"ids": "show", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _column(page: dict, name: str) -> list:
    i = page["columns"].index(name)
    return [r[i] for r in page["rows"]]


@pytest.mark.integration
def test_sorts_numbers_numerically_not_as_text(db_api, scored):
    page = _get(db_api, "scores", sort="value")

    assert _column(page, "value") == [-10.0, -1.5, 2.0, 2.0]  # as text it would be -1.5, -10, 2, 2
    assert page["sort"] == "value"


@pytest.mark.integration
def test_descending_puts_the_highest_first_and_ties_follow_the_key(db_api, scored):
    page = _get(db_api, "scores", sort="-value")

    assert _column(page, "value") == [2.0, 2.0, -1.5, -10.0]
    tied = _column(page, "id")[:2]
    assert tied == sorted(tied)  # equal values: primary-key order, so paging is stable


@pytest.mark.integration
def test_paging_through_a_sort_sees_every_row_once(db_api, scored):
    pages = [_get(db_api, "scores", sort="-value", limit=1, offset=i) for i in range(4)]

    ids = [_column(p, "id")[0] for p in pages]
    assert len(set(ids)) == 4
    assert [_column(p, "value")[0] for p in pages] == [2.0, 2.0, -1.5, -10.0]


@pytest.mark.integration
@pytest.mark.parametrize("sort, expected", [
    ("organism", ["Bos taurus", "Homo sapiens", None]),
    ("-organism", ["Homo sapiens", "Bos taurus", None]),
])
def test_nulls_sort_last_both_ways(db_api, scored, sort, expected):
    page = _get(db_api, "sequences", sort=sort, filter="source:test")

    assert _column(page, "organism") == expected


@pytest.mark.integration
def test_sort_and_filter_combine(db_api, scored):
    page = _get(db_api, "scores", sort="-value", filter="metric:ll")

    assert (page["total"], _column(page, "value")) == (3, [2.0, -1.5, -10.0])


@pytest.mark.integration
def test_no_sort_keeps_primary_key_order(db_api, scored):
    page = _get(db_api, "scores")

    assert page["sort"] is None
    assert _column(page, "id") == sorted(_column(page, "id"))


@pytest.mark.integration
def test_export_downloads_in_the_page_order(db_api, scored):
    response = db_api.get("/api/tables/public/scores/export.csv", params={"sort": "-value", "filter": "metric:ll"})

    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert [float(r["value"]) for r in rows] == [2.0, -1.5, -10.0]


@pytest.mark.integration
@pytest.mark.parametrize("sort, message", [
    ("annotations", "'annotations' can't be sorted (JSON/array)"),
    ("-nope", "'nope' doesn't exist"),
])
def test_an_unsortable_or_unknown_column_is_400_naming_the_sortable_ones(db_api, scored, sort, message):
    response = db_api.get(ROWS.format("sequences"), params={"sort": sort})

    assert response.status_code == 400
    assert message in response.json()["detail"] and "sortable: " in response.json()["detail"]


@pytest.fixture
def twelve(db_session):
    """Twelve sequences, so their hids cross from one digit to two (SEQ-9 → SEQ-10)."""
    rows = [SequenceRow.new_reference("MK", source="twelve") for _ in range(12)]
    db_session.add_all(rows)
    db_session.flush()
    return sorted(rows, key=lambda r: r.handle)


def _handles(values: list[str]) -> list[int]:
    return [int(v.split("-")[1]) for v in values]


@pytest.mark.integration
@pytest.mark.parametrize("sort, descending", [("hid", False), ("-hid", True)])
def test_human_ids_sort_by_number_not_as_text(db_api, twelve, sort, descending):
    page = _get(db_api, "sequences", sort=sort, filter="source:twelve")

    numbers = _handles(_column(page, "hid"))
    assert numbers == sorted(numbers, reverse=descending)  # as text: SEQ-1, SEQ-10, SEQ-11, SEQ-12, SEQ-2, …


@pytest.mark.integration
def test_joined_human_ids_sort_by_number_too(db_api, db_session, twelve):
    run = Run(model_name="mock", model_version="0.1", task="score", status="succeeded")
    db_session.add(run)
    db_session.flush()
    db_session.add_all([Score(run_id=run.id, sequence_id=r.id, metric="twelve", value=0.0) for r in twelve])
    db_session.flush()

    page = _get(db_api, "scores", sort="sequence_hid", filter="metric:twelve")

    numbers = _handles(_column(page, "sequence_hid"))
    assert numbers == sorted(numbers) and len(numbers) == 12


@pytest.mark.integration
def test_the_hid_dropdown_lists_values_in_the_same_numeric_order(db_api, twelve):
    response = db_api.get("/api/tables/public/sequences/columns/hid/values", params={"filter": "source:twelve"})

    numbers = _handles(response.json()["values"])
    assert numbers == sorted(numbers)
