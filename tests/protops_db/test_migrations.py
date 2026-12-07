"""Migration tests for protops-db.

Runs against a real, disposable Postgres — never SQLite (the schema depends on
Postgres-specific behavior). The database is **provisioned by the suite itself**: `clean_schema`
takes `_test_database` (tests/conftest.py), which creates a throwaway `protops_test_*` database for
the session and points `DATABASE_URL` at it.

This file used to carry a module-level `skipif("DATABASE_URL" not in os.environ)`. It is gone
deliberately and must not come back: marks are evaluated at **collection** time, before
any fixture runs, so no amount of provisioning could satisfy it — all 26 tests here skipped
silently whenever `DATABASE_URL` happened to be unset, which made a green run look like a full one.
The `integration` marker stays; the skip does not.

Why `clean_schema` takes `_test_database` rather than relying on the marker alone: these tests reach
the database through `os.environ["DATABASE_URL"]` and `alembic_config()` directly, never through
`db_engine`. Without the fixture they would run against whatever `DATABASE_URL` held — and
`clean_schema` opens with `downgrade base`, which drops every table in it.
"""

import os

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError

from protops_db.migrations import alembic_config

pytestmark = pytest.mark.integration


@pytest.fixture
def clean_schema(_test_database):
    """Each test starts at `base`; teardown restores `head`.

    Restoring to `head` (not `base`) matters now that other test
    modules share this database via conftest.py's session-scoped
    `db_engine` fixture — this file's tests must never strand
    the schema at a non-head revision for whichever test runs next,
    regardless of execution order.

    `_test_database` is what makes the opening `downgrade base` safe: it guarantees the database
    being wiped is one the suite created for this session, not the caller's.
    """
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    yield cfg
    command.upgrade(cfg, "head")


def test_upgrade_head_creates_expected_tables(clean_schema):
    command.upgrade(clean_schema, "head")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    assert {"sequences", "structures", "runs", "scores", "run_inputs", "run_input_parts"} <= tables
    assert {"run_shards", "compute_hosts", "compute_leases", "runners", "runner_claims"} <= tables  # the workload tables
    assert "pools" not in tables  # dropped with the one-runner-per-run change (b7d2e5f1c3a8)
    assert "run_items" not in tables  # became run_inputs + run_input_parts


def test_sequences_schema_matches_spec(clean_schema):
    command.upgrade(clean_schema, "head")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)

    columns = {c["name"]: c for c in inspector.get_columns("sequences")}
    assert columns["id"]["nullable"] is False
    assert columns["run_id"]["nullable"] is True
    assert columns["input_item_id"]["nullable"] is True  # lineage: the input item (IPT-n) it came out of
    assert columns["source"]["nullable"] is True
    assert columns["organism"]["nullable"] is True
    assert columns["annotations"]["nullable"] is True
    assert columns["sequence"]["nullable"] is False

    fks = {fk["referred_table"]: fk["constrained_columns"] for fk in inspector.get_foreign_keys("sequences")}
    assert "sequences" not in fks  # no parent_id: a sequence no longer points at a sequence
    assert fks["runs"] == ["run_id"]
    assert fks["run_inputs"] == ["input_item_id"]


def test_structures_schema_matches_spec(clean_schema):
    command.upgrade(clean_schema, "head")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)

    columns = {c["name"]: c for c in inspector.get_columns("structures")}
    assert columns["sequence_id"]["nullable"] is True  # an imported structure has no sequence
    assert columns["run_id"]["nullable"] is True
    assert columns["storage_uri"]["nullable"] is False
    assert columns["format"]["nullable"] is False

    fks = {fk["referred_table"]: fk["constrained_columns"] for fk in inspector.get_foreign_keys("structures")}
    assert fks["sequences"] == ["sequence_id"]
    assert fks["runs"] == ["run_id"]


def test_runs_schema_matches_spec(clean_schema):
    command.upgrade(clean_schema, "head")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)

    columns = {c["name"]: c for c in inspector.get_columns("runs")}
    required_not_null = {
        "id",
        "model_name",
        "model_version",
        "task",
        "params",
        "status",
        "processed_count",
        "produced_count",
        "created_at",
        "updated_at",
    }
    nullable = {
        "model_endpoint",
        "total_expected",
        "error_summary",
        "git_sha",
        "log_uri",
        "report_uri",
        "started_at",
        "finished_at",
        "gpu",  # null = CPU
        "submitted_by",
        "model_image",
        "request",
    }
    for col in required_not_null:
        assert columns[col]["nullable"] is False, col
    for col in nullable:
        assert columns[col]["nullable"] is True, col


def test_scores_schema_matches_spec(clean_schema):
    command.upgrade(clean_schema, "head")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)

    columns = {c["name"]: c for c in inspector.get_columns("scores")}
    assert columns["run_id"]["nullable"] is False
    assert columns["sequence_id"]["nullable"] is True  # a score may be of a structure alone
    assert columns["structure_id"]["nullable"] is True
    assert columns["metric"]["nullable"] is False
    assert columns["value"]["nullable"] is False

    fks = {fk["referred_table"]: fk["constrained_columns"] for fk in inspector.get_foreign_keys("scores")}
    assert fks["runs"] == ["run_id"]
    assert fks["sequences"] == ["sequence_id"]
    assert fks["structures"] == ["structure_id"]


def test_downgrade_reverses_cleanly(clean_schema):
    command.upgrade(clean_schema, "head")
    command.downgrade(clean_schema, "base")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)
    tables = set(inspector.get_table_names()) - {"alembic_version"}

    assert tables == set()


def _json_column_types(engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT table_name || '.' || column_name, data_type FROM information_schema.columns"
            " WHERE (table_name, column_name) IN (('sequences', 'annotations'), ('runs', 'params'))"
        )
        return dict(rows.all())


def test_json_columns_are_jsonb_and_downgrade_to_json(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])

    command.upgrade(clean_schema, "head")
    assert _json_column_types(engine) == {"sequences.annotations": "jsonb", "runs.params": "jsonb"}

    command.downgrade(clean_schema, "a9ea6a914738")
    assert _json_column_types(engine) == {"sequences.annotations": "json", "runs.params": "json"}


def _console_can_select_sequences(engine) -> bool:
    with engine.connect() as conn:
        return conn.exec_driver_sql("SELECT has_table_privilege('protops_console', 'sequences', 'SELECT')").scalar_one()


def test_console_role_gets_select_and_loses_it_on_downgrade(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])

    command.upgrade(clean_schema, "head")
    assert _console_can_select_sequences(engine)

    command.downgrade(clean_schema, "c5ab478d33c9")
    assert not _console_can_select_sequences(engine)


def _runs_check_constraints(engine) -> set[str]:
    return {c["name"] for c in inspect(engine).get_check_constraints("runs")}


def test_runs_status_is_constrained_to_spec_values(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])

    command.upgrade(clean_schema, "head")
    assert "ck_runs_status" in _runs_check_constraints(engine)

    command.downgrade(clean_schema, "cd37c20322dc")
    assert "ck_runs_status" not in _runs_check_constraints(engine)


def test_runs_task_follows_the_registry_not_a_db_list(clean_schema):
    """`ck_runs_task` is gone at head (tasks are protops_core.tasks), and back on downgrade."""
    engine = create_engine(os.environ["DATABASE_URL"])

    command.upgrade(clean_schema, "head")
    assert "ck_runs_task" not in _runs_check_constraints(engine)

    command.downgrade(clean_schema, "f3a8d2c61b07")
    assert "ck_runs_task" in _runs_check_constraints(engine)


def test_downgrading_structures_sequence_id_drops_unlinked_structures(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "head")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO structures (id, storage_uri, format) VALUES (gen_random_uuid(), 'file:///x.pdb', 'pdb')"
        )

    command.downgrade(clean_schema, "ef2ea4921225")
    columns = {c["name"]: c for c in inspect(engine).get_columns("structures")}
    assert columns["sequence_id"]["nullable"] is False
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM structures").scalar_one() == 0


def test_handles_backfill_existing_rows_and_continue_after_them(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "b7d41e0c9a52")
    with engine.begin() as conn:
        for created_at in ("2026-01-02", "2026-01-01"):
            conn.exec_driver_sql(
                "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, "
                "produced_count, input_refs, output_refs, created_at, updated_at) VALUES (gen_random_uuid(), "
                f"'m', '1', 'score', '{{}}', 'queued', 0, 0, '{{}}', '{{}}', '{created_at}', now())"
            )
        conn.exec_driver_sql("INSERT INTO sequences (id, sequence) VALUES (gen_random_uuid(), 'MKT')")

    command.upgrade(clean_schema, "head")

    with engine.begin() as conn:
        runs = conn.exec_driver_sql("SELECT handle FROM runs ORDER BY created_at").scalars().all()
        assert runs == [1, 2]  # numbered in created_at order
        conn.exec_driver_sql("INSERT INTO sequences (id, sequence) VALUES (gen_random_uuid(), 'GGS')")
        handles = conn.exec_driver_sql("SELECT handle FROM sequences ORDER BY handle").scalars().all()
        assert handles == [1, 2]  # the identity continues after the backfill

    command.downgrade(clean_schema, "b7d41e0c9a52")
    assert "handle" not in {c["name"] for c in inspect(engine).get_columns("runs")}
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_hid_columns_are_generated_from_handles_and_dropped_on_downgrade(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "d4f1a8c2e7b3")  # before the hid columns
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO sequences (id, sequence) VALUES (gen_random_uuid(), 'MKT')")

    command.upgrade(clean_schema, "head")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT hid FROM sequences").scalar_one() == "SEQ-1"  # existing rows too

    command.downgrade(clean_schema, "d4f1a8c2e7b3")
    assert "hid" not in {c["name"] for c in inspect(engine).get_columns("sequences")}
    command.downgrade(clean_schema, "base")  # drop the committed row; later tests expect empty tables


def _insert_run(conn) -> str:
    return conn.exec_driver_sql(
        "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, produced_count, "
        "created_at, updated_at) VALUES (gen_random_uuid(), 'm', '1', 'score', '{}', "
        "'queued', 0, 0, now(), now()) RETURNING id"
    ).scalar_one()


def test_run_inputs_schema_matches_spec(clean_schema):
    """One row per input item with its own IPT-n; what it was given is its parts."""
    command.upgrade(clean_schema, "head")
    inspector = inspect(create_engine(os.environ["DATABASE_URL"]))

    columns = {c["name"]: c for c in inspector.get_columns("run_inputs")}
    assert [columns[c]["nullable"] for c in ("id", "handle", "hid", "run_id", "item")] == [False] * 5
    assert {fk["referred_table"]: fk["constrained_columns"] for fk in inspector.get_foreign_keys("run_inputs")} \
        == {"runs": ["run_id"]}
    assert {tuple(u["column_names"]) for u in inspector.get_unique_constraints("run_inputs")} \
        >= {("run_id", "item"), ("handle",)}

    parts = {c["name"]: c for c in inspector.get_columns("run_input_parts")}
    assert [parts[c]["nullable"] for c in ("id", "input_id", "input_type", "ref_id")] == [False] * 4
    fks = {fk["referred_table"]: fk["constrained_columns"] for fk in inspector.get_foreign_keys("run_input_parts")}
    assert fks == {"run_inputs": ["input_id"]}  # ref_id has none: its table depends on `input_type`
    assert {tuple(u["column_names"]) for u in inspector.get_unique_constraints("run_input_parts")} \
        == {("input_id", "input_type")}

    for table in ("sequences", "structures", "scores"):
        columns = {c["name"] for c in inspector.get_columns(table)}
        assert "input_item_id" in columns and "item_id" not in columns


def test_pro122_moves_the_manifest_to_items_and_parts_and_back(clean_schema):
    """Existing manifests and lineage survive that migration both ways: each (run, item) becomes one
    IPT-n row with one part per kind, and outputs point at it through input_item_id."""
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "d8b3c40f5e21")
    with engine.begin() as conn:
        run = conn.exec_driver_sql(
            "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, "
            "produced_count, created_at, updated_at) VALUES (gen_random_uuid(), 'm', '1', 'generate', '{}', "
            "'succeeded', 0, 0, now(), now()) RETURNING id"
        ).scalar_one()
        parent = conn.exec_driver_sql(
            "INSERT INTO sequences (id, sequence) VALUES (gen_random_uuid(), 'MKT') RETURNING id"
        ).scalar_one()
        backbone = conn.exec_driver_sql(
            "INSERT INTO structures (id, storage_uri, format) VALUES (gen_random_uuid(), 'u', 'pdb') RETURNING id"
        ).scalar_one()
        for item, kind, ref in (("1", "sequence", parent), ("1", "structure", backbone), ("2", "sequence", parent)):
            conn.exec_driver_sql(
                "INSERT INTO run_items (id, run_id, item_id, kind, ref_id) VALUES (gen_random_uuid(), %s, %s, %s, %s)",
                (run, item, kind, ref),
            )
        design = conn.exec_driver_sql(
            "INSERT INTO sequences (id, sequence, run_id, item_id) VALUES (gen_random_uuid(), 'MKV', %s, '1') "
            "RETURNING id", (run,)
        ).scalar_one()
        conn.exec_driver_sql(
            "INSERT INTO scores (id, run_id, sequence_id, structure_id, item_id, metric, value) "
            "VALUES (gen_random_uuid(), %s, %s, %s, '1', 'm', 1.0)", (run, design, backbone),
        )

    command.upgrade(clean_schema, "head")

    with engine.begin() as conn:
        items = conn.exec_driver_sql(
            "SELECT item, hid FROM run_inputs WHERE run_id = %s ORDER BY handle", (run,)
        ).all()
        assert [i for i, _ in items] == ["1", "2"] and all(h.startswith("IPT-") for _, h in items)
        assert conn.exec_driver_sql(
            "SELECT p.input_type, p.ref_id FROM run_input_parts p JOIN run_inputs i ON i.id = p.input_id "
            "WHERE i.run_id = %s AND i.item = '1' ORDER BY p.input_type", (run,)
        ).all() == [("sequence", parent), ("structure", backbone)]  # two rows, one item
        for table in ("sequences", "scores"):
            assert conn.exec_driver_sql(
                f"SELECT i.item FROM {table} o JOIN run_inputs i ON i.id = o.input_item_id WHERE o.run_id = %s",
                (run,),
            ).scalar_one() == "1"
        assert conn.exec_driver_sql(
            "SELECT input_item_id FROM sequences WHERE id = %s", (parent,)
        ).scalar_one() is None  # imported: no run made it

    command.downgrade(clean_schema, "d8b3c40f5e21")

    with engine.begin() as conn:
        assert sorted(conn.exec_driver_sql(
            "SELECT item_id, kind FROM run_items WHERE run_id = %s", (run,)
        ).all()) == [("1", "sequence"), ("1", "structure"), ("2", "sequence")]
        assert conn.exec_driver_sql("SELECT item_id FROM sequences WHERE id = %s", (design,)).scalar_one() == "1"
        assert conn.exec_driver_sql("SELECT item_id FROM scores WHERE run_id = %s", (run,)).scalar_one() == "1"
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_a_score_needs_a_sequence_or_a_structure(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "head")

    with pytest.raises(IntegrityError, match="ck_scores_sequence_or_structure"):
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO scores (id, run_id, metric, value) VALUES (gen_random_uuid(), %(run)s, 'm', 1.0)",
                {"run": _insert_run(conn)},
            )


def test_content_hash_is_unique_only_where_set(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "head")
    insert = "INSERT INTO structures (id, storage_uri, format, content_hash) VALUES (gen_random_uuid(), 'u', 'pdb', %s)"
    with engine.begin() as conn:
        for content_hash in (None, None, "abc"):  # several legacy rows without a hash are fine
            conn.exec_driver_sql(insert, (content_hash,))

    with pytest.raises(IntegrityError, match="uq_structures_content_hash"):
        with engine.begin() as conn:
            conn.exec_driver_sql(insert, ("abc",))
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_downgrade_drops_structure_only_scores_and_the_new_objects(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "head")
    with engine.begin() as conn:
        run = _insert_run(conn)
        structure = conn.exec_driver_sql(
            "INSERT INTO structures (id, storage_uri, format) VALUES (gen_random_uuid(), 'u', 'pdb') RETURNING id"
        ).scalar_one()
        sequence = conn.exec_driver_sql(
            "INSERT INTO sequences (id, sequence) VALUES (gen_random_uuid(), 'MKT') RETURNING id"
        ).scalar_one()
        insert = "INSERT INTO scores (id, run_id, sequence_id, structure_id, metric, value) VALUES (gen_random_uuid(), %s, %s, %s, 'm', 1.0)"
        conn.exec_driver_sql(insert, (run, None, structure))  # structure only: no place in the old schema
        conn.exec_driver_sql(insert, (run, sequence, structure))  # keeps its sequence

    command.downgrade(clean_schema, "e7c3b91d5a20")
    inspector = inspect(engine)
    assert "run_items" not in inspector.get_table_names()
    assert "content_hash" not in {c["name"] for c in inspector.get_columns("structures")}
    columns = {c["name"]: c for c in inspector.get_columns("scores")}
    assert "structure_id" not in columns and columns["sequence_id"]["nullable"] is False
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM scores").scalar_one() == 1
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_pro103_backfills_lineage_from_parent_id_and_the_old_manifest(clean_schema):
    """This migration must not lose existing lineage: a design's `parent_id` becomes the
    run item it came out of, and the old two-column manifest becomes one row per kind."""
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "b7e2f5a9c3d1")
    with engine.begin() as conn:
        run = _insert_run_with_refs(conn)
        parent, design = (
            conn.exec_driver_sql(
                "INSERT INTO sequences (id, sequence, run_id, parent_id) "
                "VALUES (gen_random_uuid(), %s, %s, %s) RETURNING id", (seq, run_id, parent_id)
            ).scalar_one()
            for seq, run_id, parent_id in (("MKT", None, None), ("MKV", run, None))
        )
        structure = conn.exec_driver_sql(
            "INSERT INTO structures (id, storage_uri, format) VALUES (gen_random_uuid(), 'u', 'pdb') RETURNING id"
        ).scalar_one()
        # the old manifest: one row holding both kinds
        conn.exec_driver_sql(
            "INSERT INTO run_items (run_id, item_id, sequence_id, structure_id) VALUES (%s, '1', %s, %s)",
            (run, parent, structure),
        )
        conn.exec_driver_sql("UPDATE sequences SET parent_id = %s WHERE id = %s", (parent, design))
        conn.exec_driver_sql(
            "INSERT INTO scores (id, run_id, sequence_id, structure_id, metric, value) "
            "VALUES (gen_random_uuid(), %s, %s, %s, 'm', 1.0)", (run, parent, structure),
        )

    command.upgrade(clean_schema, "c2f70b9e14a8")

    with engine.begin() as conn:
        manifest = conn.exec_driver_sql(
            "SELECT kind, ref_id FROM run_items WHERE run_id = %s ORDER BY kind", (run,)
        ).all()
        assert manifest == [("sequence", parent), ("structure", structure)]  # one row became two
        assert conn.exec_driver_sql(
            "SELECT item_id FROM sequences WHERE id = %s", (design,)
        ).scalar_one() == "1"  # its parent_id resolved to the item holding that parent
        assert conn.exec_driver_sql("SELECT item_id FROM scores WHERE run_id = %s", (run,)).scalar_one() == "1"
        assert conn.exec_driver_sql(
            "SELECT item_id FROM sequences WHERE id = %s", (parent,)
        ).scalar_one() is None  # imported: no run made it

    command.downgrade(clean_schema, "b7e2f5a9c3d1")

    with engine.begin() as conn:
        assert conn.exec_driver_sql(
            "SELECT parent_id FROM sequences WHERE id = %s", (design,)
        ).scalar_one() == parent  # the round trip restores what parent_id can hold
        assert conn.exec_driver_sql(
            "SELECT sequence_id, structure_id FROM run_items WHERE run_id = %s", (run,)
        ).one() == (parent, structure)
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def _insert_run_with_refs(conn) -> str:
    """A RUN at the earlier revision, where input_refs/output_refs still exist."""
    return conn.exec_driver_sql(
        "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, produced_count, "
        "input_refs, output_refs, created_at, updated_at) VALUES (gen_random_uuid(), 'm', '1', 'generate', '{}', "
        "'succeeded', 0, 0, '{}', '{}', now(), now()) RETURNING id"
    ).scalar_one()


def test_pro103_rebuilds_a_manifest_for_runs_from_before_run_items_existed(clean_schema):
    """Older runs have `parent_id` but no manifest to resolve it against, so the migration
    builds one from the parents their outputs name — otherwise their lineage is dropped."""
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "b7e2f5a9c3d1")
    with engine.begin() as conn:
        run = _insert_run_with_refs(conn)
        parent = conn.exec_driver_sql(
            "INSERT INTO sequences (id, sequence) VALUES (gen_random_uuid(), 'MKT') RETURNING id"
        ).scalar_one()
        designs = [
            conn.exec_driver_sql(
                "INSERT INTO sequences (id, sequence, run_id, parent_id) "
                "VALUES (gen_random_uuid(), %s, %s, %s) RETURNING id", (seq, run, parent)
            ).scalar_one()
            for seq in ("MKV", "MKA")
        ]
        # chained: a design of a design, the case a two-level model could not express
        chained = conn.exec_driver_sql(
            "INSERT INTO sequences (id, sequence, run_id, parent_id) "
            "VALUES (gen_random_uuid(), 'MKW', %s, %s) RETURNING id", (run, designs[0])
        ).scalar_one()
        assert conn.exec_driver_sql("SELECT count(*) FROM run_items").scalar_one() == 0

    command.upgrade(clean_schema, "c2f70b9e14a8")

    with engine.begin() as conn:
        lineage = dict(conn.exec_driver_sql(
            "SELECT s.id, ri.ref_id FROM sequences s "
            "JOIN run_items ri ON ri.run_id = s.run_id AND ri.item_id = s.item_id "
            "WHERE s.run_id IS NOT NULL", ()
        ).all())
        assert {lineage[d] for d in designs} == {parent}
        assert lineage[chained] == designs[0]  # the chain survives as two items
    command.downgrade(clean_schema, "base")


def test_pro100_rewrites_absolute_local_storage_uris_as_keys(clean_schema):
    """A file written by the API container was recorded as its own absolute path, unreadable
    from the CLI's root. The migration turns those into keys; s3:// URIs are left alone."""
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "c2f70b9e14a8")
    with engine.begin() as conn:
        run = conn.exec_driver_sql(
            "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, "
            "produced_count, log_uri, report_uri, created_at, updated_at) VALUES (gen_random_uuid(), "
            "'m', '1', 'score', '{}', 'succeeded', 0, 0, "
            "'/data/protops-storage/runs/RUN-1/log.txt', '/data/protops-storage/runs/RUN-1/report.html', "
            "now(), now()) RETURNING id"
        ).scalar_one()
        for uri in ("/data/protops-storage/structures/STR-1.pdb", "s3://a-bucket/structures/STR-2.pdb"):
            conn.exec_driver_sql(
                "INSERT INTO structures (id, storage_uri, format) VALUES (gen_random_uuid(), %s, 'pdb')", (uri,)
            )

    command.upgrade(clean_schema, "head")

    with engine.begin() as conn:
        assert sorted(conn.exec_driver_sql("SELECT storage_uri FROM structures").scalars()) == [
            "s3://a-bucket/structures/STR-2.pdb",  # already root-independent
            "structures/STR-1.pdb",
        ]
        assert conn.exec_driver_sql(
            "SELECT log_uri, report_uri FROM runs WHERE id = %s", (run,)
        ).one() == ("runs/RUN-1/log.txt", "runs/RUN-1/report.html")
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_pro133_workload_tables_match_spec(clean_schema):
    command.upgrade(clean_schema, "head")

    inspector = inspect(create_engine(os.environ["DATABASE_URL"]))

    def fks(table):
        return {fk["referred_table"]: fk["constrained_columns"] for fk in inspector.get_foreign_keys(table)}

    assert "pools" not in fks("runs")
    assert fks("run_shards") == {"runs": ["run_id"], "runners": ["runner_id"]}
    assert fks("compute_leases") == {"compute_hosts": ["host_id"], "runners": ["runner_id"], "run_shards": ["shard_id"]}
    assert fks("runners") == {"compute_hosts": ["host_id"], "runs": ["run_id"], "runners": ["parent_id"]}
    shard_index = {u["name"]: u for u in inspector.get_unique_constraints("run_shards")}["uq_run_shards_run_id_shard_index"]
    assert shard_index["column_names"] == ["run_id", "shard_index"]
    assert fks("runner_claims") == {"runners": ["runner_id"], "run_shards": ["shard_id"]}
    open_lease = {i["name"]: i for i in inspector.get_indexes("compute_leases")}["uq_compute_leases_open_device"]
    assert open_lease["unique"] and open_lease["column_names"] == ["host_id", "device"]
    assert "claimable_shards" in inspector.get_view_names()


def test_pro133_gives_every_existing_run_one_shard_with_its_progress(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "a3d9f1c7b2e4")
    with engine.begin() as conn:
        for status, cursor in (("succeeded", "page-9"), ("running", "page-2"), ("queued", None)):
            conn.exec_driver_sql(
                "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, "
                "produced_count, result_cursor, model_endpoint, created_at, updated_at) VALUES "
                "(gen_random_uuid(), 'm', '1', 'score', '{}', %s, 4, 4, %s, 'http://m:8000', now(), now())",
                (status, cursor),
            )

    command.upgrade(clean_schema, "head")

    with engine.begin() as conn:
        rows = conn.exec_driver_sql(
            "SELECT r.hid, s.hid, s.status, s.result_cursor, s.processed_count, s.model_endpoint, s.runner_id "
            "FROM run_shards s JOIN runs r ON r.id = s.run_id ORDER BY s.handle"
        ).all()
        assert [tuple(row) for row in rows] == [
            ("RUN-1", "SHD-1", "succeeded", "page-9", 4, "http://m:8000", None),
            ("RUN-2", "SHD-2", "running", "page-2", 4, "http://m:8000", None),
            ("RUN-3", "SHD-3", "queued", None, 4, "http://m:8000", None),
        ]
        # Unfinished, unowned shards are claimable; each old run is one shard, number 0.
        assert conn.exec_driver_sql("SELECT count(*) FROM claimable_shards").scalar_one() == 2
        assert set(conn.exec_driver_sql("SELECT shard_index FROM run_shards").scalars()) == {0}
        assert set(conn.exec_driver_sql("SELECT n_shards FROM runs").scalars()) == {1}

    command.downgrade(clean_schema, "a3d9f1c7b2e4")
    tables = set(inspect(engine).get_table_names())
    assert not tables & {"pools", "run_shards", "compute_hosts", "compute_leases", "runners", "runner_claims"}
    assert "pool" not in {c["name"] for c in inspect(engine).get_columns("runs")}
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_pro157_reshapes_the_pool_schema_into_one_runner_per_run(clean_schema):
    """b7d2e5f1c3a8 on a database that used pools: shards get numbers, runs their shard count,
    hosts lose the old 'cpu' slot, idle/budget exits become 'done', and pools are gone. The
    downgrade brings the pools table back, empty."""
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "e1b6c4a9d7f2")  # the pool-based workload schema
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO pools (name, launcher, created_at, updated_at) VALUES ('lab', 'local', now(), now())")
        run = conn.exec_driver_sql(
            "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, "
            "produced_count, pool, created_at, updated_at) VALUES (gen_random_uuid(), 'm', '1', 'score', '{}', "
            "'queued', 0, 0, 'lab', now(), now()) RETURNING id"
        ).scalar_one()
        for _ in range(2):  # two shards, as the pool-era runner code would have made them
            conn.exec_driver_sql(
                "INSERT INTO run_shards (id, run_id, status, processed_count, produced_count, attempt, created_at, "
                "updated_at) VALUES (gen_random_uuid(), %s, 'queued', 0, 0, 0, now(), now())", (run,)
            )
        host = conn.exec_driver_sql(
            "INSERT INTO compute_hosts (id, name, pool, launcher, spot, devices, status, started_at, last_seen_at) "
            "VALUES (gen_random_uuid(), 'lab-1', 'lab', 'local', false, '{0,cpu}', 'healthy', now(), now()) RETURNING id"
        ).scalar_one()
        conn.exec_driver_sql(
            "INSERT INTO runners (id, host_id, pools, launcher, status, shards_claimed, shards_finished, active_shards, "
            "exit_reason, started_at, heartbeat_at) VALUES (gen_random_uuid(), %s, '{lab}', 'manual', 'stopped', "
            "0, 0, 0, 'idle', now(), now())", (host,)
        )

    command.upgrade(clean_schema, "head")

    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT n_shards FROM runs WHERE id = %s", (run,)).scalar_one() == 2
        assert list(conn.exec_driver_sql(
            "SELECT shard_index FROM run_shards WHERE run_id = %s ORDER BY handle", (run,)).scalars()) == [0, 1]
        assert conn.exec_driver_sql("SELECT devices FROM compute_hosts").scalar_one() == ["0"]
        assert conn.exec_driver_sql("SELECT exit_reason FROM runners").scalar_one() == "done"
    inspector = inspect(engine)
    assert "pools" not in inspector.get_table_names()
    assert not {"pool", "hold_on_failure_s"} & {c["name"] for c in inspector.get_columns("runs")}
    assert not {"pools", "budget"} & {c["name"] for c in inspector.get_columns("runners")}

    command.downgrade(clean_schema, "e1b6c4a9d7f2")
    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM pools").scalar_one() == 0
        assert conn.exec_driver_sql("SELECT exit_reason FROM runners").scalar_one() == "idle"
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_pro136_drops_runs_result_cursor_and_restores_it_from_the_shard(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "b7d2e5f1c3a8")
    with engine.begin() as conn:
        run = conn.exec_driver_sql(
            "INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, produced_count, "
            "result_cursor, n_shards, created_at, updated_at) VALUES (gen_random_uuid(), 'm', '1', 'score', '{}', "
            "'running', 0, 0, 'page-3', 1, now(), now()) RETURNING id").scalar_one()
        conn.exec_driver_sql(
            "INSERT INTO run_shards (id, run_id, shard_index, status, processed_count, produced_count, attempt, "
            "result_cursor, created_at, updated_at) VALUES (gen_random_uuid(), %s, 0, 'running', 0, 0, 0, 'page-3', "
            "now(), now())", (run,))

    command.upgrade(clean_schema, "f4c2a7e9b1d3")
    assert "result_cursor" not in {c["name"] for c in inspect(engine).get_columns("runs")}

    command.downgrade(clean_schema, "b7d2e5f1c3a8")
    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT result_cursor FROM runs WHERE id = %s", (run,)).scalar_one() == "page-3"
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables


def test_pro355_fills_runs_reproduced_from_from_the_request_handle(clean_schema):
    engine = create_engine(os.environ["DATABASE_URL"])
    command.upgrade(clean_schema, "a7d3e9b1c4f2")
    insert = ("INSERT INTO runs (id, model_name, model_version, task, params, status, processed_count, produced_count, "
              "n_shards, request, created_at, updated_at) VALUES (gen_random_uuid(), 'm', '1', 'score', '{}', 'succeeded', 0, 0, "
              "1, %s, now(), now()) RETURNING id, hid")
    with engine.begin() as conn:
        source_id, source_hid = conn.exec_driver_sql(insert, ("{}",)).one()
        copy_id = conn.exec_driver_sql(insert, (f'{{"reproduced_from": "{source_hid}"}}',)).scalar_one()

    command.upgrade(clean_schema, "b4d1f6a8c2e7")
    with engine.begin() as conn:
        rows = dict(conn.exec_driver_sql("SELECT id, reproduced_from FROM runs").all())
    assert rows == {source_id: None, copy_id: source_id}

    command.downgrade(clean_schema, "a7d3e9b1c4f2")
    assert "reproduced_from" not in {c["name"] for c in inspect(engine).get_columns("runs")}
    command.downgrade(clean_schema, "base")  # drop the committed rows; later tests expect empty tables
