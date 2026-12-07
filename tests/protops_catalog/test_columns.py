"""Unit tests for the catalog's column display order, no DB: pure SQLAlchemy tables."""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, MetaData, String, Table, Text
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from protops_catalog.columns import display_select, hid_name, is_hidden_by_default


def _tables() -> dict[str, Table]:
    meta = MetaData()
    runs = Table(
        "runs", meta,
        Column("id", UUID, primary_key=True),
        Column("handle", Integer),
        Column("params", JSONB),
        Column("hid", String),
        Column("model_name", String),
        Column("status", String),
        Column("created_at", DateTime),
        Column("task", String),
        Column("input_refs", ARRAY(UUID)),
    )
    sequences = Table(
        "sequences", meta,
        Column("id", UUID, primary_key=True),
        Column("handle", Integer),
        Column("hid", String),
        Column("parent_id", UUID, ForeignKey("sequences.id")),
        Column("run_id", UUID, ForeignKey("runs.id")),
        Column("sequence", Text),
        Column("source", String),
    )
    scores = Table(
        "scores", meta,
        Column("id", UUID, primary_key=True),
        Column("run_id", UUID, ForeignKey("runs.id")),
        Column("sequence_id", UUID, ForeignKey("sequences.id")),
        Column("metric", String),
        Column("value", postgresql.DOUBLE_PRECISION),
    )
    plain = Table("plain", meta, Column("item_id", String, primary_key=True), Column("ref_id", UUID, ForeignKey("plain.item_id")))
    return {"runs": runs, "sequences": sequences, "scores": scores, "plain": plain}


def _columns(table: Table) -> list[str]:
    return list(display_select(table).selected_columns.keys())


def test_hid_first_lead_columns_next_long_ids_last():
    assert _columns(_tables()["runs"]) == [
        "hid", "task", "status", "model_name", "created_at", "params", "handle", "id", "input_refs",
    ]


def test_fk_hids_follow_the_own_hid_including_a_self_reference():
    assert _columns(_tables()["sequences"]) == [
        "hid", "parent_hid", "run_hid", "source", "sequence", "handle", "id", "parent_id", "run_id",
    ]


def test_a_table_without_its_own_hid_starts_with_its_fk_hids():
    assert _columns(_tables()["scores"]) == [
        "run_hid", "sequence_hid", "metric", "value", "id", "run_id", "sequence_id",
    ]


def test_fk_to_a_table_without_hid_is_not_joined():
    assert _columns(_tables()["plain"]) == ["item_id", "ref_id"]


def test_each_fk_joins_its_own_alias():
    sql = str(display_select(_tables()["sequences"]).compile(dialect=postgresql.dialect()))

    assert "LEFT OUTER JOIN sequences AS parent_hid_src" in sql
    assert "LEFT OUTER JOIN runs AS run_hid_src" in sql


def test_hid_name_strips_the_id_suffix():
    tables = _tables()
    assert hid_name(tables["sequences"].c.parent_id) == "parent_hid"
    assert hid_name(tables["scores"].c.run_id) == "run_hid"


def test_hidden_by_default_is_every_uuid_plus_handle_and_content_hash():
    """One rule, by type and two names, so it holds for tables that don't exist yet."""
    table = Table(
        "things", MetaData(),
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("handle", Integer),
        Column("hid", String),
        Column("owner_id", UUID(as_uuid=True)),
        Column("refs", ARRAY(UUID(as_uuid=True))),
        Column("content_hash", String),
        Column("result_cursor", String),
        Column("storage_uri", String),
    )
    hidden = {c.name for c in table.columns if is_hidden_by_default(c)}

    assert hidden == {"id", "handle", "owner_id", "refs", "content_hash"}
