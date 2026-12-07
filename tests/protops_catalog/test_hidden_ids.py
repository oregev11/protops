"""Machine ids are hidden by default in every table, browser and exports alike.

The rule is generic (`protops_catalog.columns.is_hidden_by_default`: every uuid column plus
`handle` and `content_hash`), so these tests don't list tables: they walk whatever
`GET /api/tables` exposes. A new table or column that would show a uuid by default fails here.
"""

import csv
import io
import re

import pytest

from protops_db import kinds
from protops_db.models import Run, Score, SequenceRow, Structure
from protops_db.runs import InputItem, add_run_inputs
from protops_db.workloads import claim_next_shard, create_shard, lease_gpus, register_host, register_runner

pytestmark = pytest.mark.integration

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@pytest.fixture
def every_table_has_a_row(db_session):
    """One row in every table, every FK set, so a leaked uuid has a value to show."""
    run = Run(model_name="mock", model_version="0.1", task="score", status="running")  # claimable
    parent = SequenceRow.new_reference("MKT", source="test")
    db_session.add_all([run, parent])
    db_session.flush()
    backbone = Structure(storage_uri="structures/STR-1.pdb", format="pdb", sequence_id=parent.id,
                         run_id=run.id, content_hash="ab" * 32)
    db_session.add(backbone)
    db_session.flush()
    (item,) = add_run_inputs(db_session, run.id,
                             [InputItem("1", ((kinds.SEQUENCE, parent.id), (kinds.STRUCTURE, backbone.id)))])
    design = SequenceRow.new_derived("MKV", run_id=run.id, input_item_id=item.id)
    db_session.add(design)
    db_session.flush()
    db_session.add(Score(run_id=run.id, sequence_id=design.id, structure_id=backbone.id,
                         input_item_id=item.id, metric="ll", value=-1.0))
    create_shard(db_session, run.id, shard_index=0)  # the workload rows: shard, host, runner, lease, claim
    host = register_host(db_session, name="lab-1", devices=["0"], gpu_type="A10G")
    runner = register_runner(db_session, host_id=host.id, run_id=run.id)
    claim_next_shard(db_session, runner.id, lease_ids=[l.id for l in lease_gpus(db_session, host.id, runner.id)])
    db_session.flush()
    return {"run": run, "design": design}


def _tables(db_api) -> list[dict]:
    return db_api.get("/api/tables").json()["tables"]


def _rows(db_api, name: str, **params) -> dict:
    response = db_api.get(f"/api/tables/public/{name}/rows", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _export(db_api, name: str, ext: str, **params) -> list[list[str]]:
    response = db_api.get(f"/api/tables/public/{name}/export.{ext}", params=params)
    assert response.status_code == 200, response.text
    return list(csv.reader(io.StringIO(response.text), delimiter="\t" if ext == "tsv" else ","))


def test_every_table_hides_machine_ids_by_default(db_api, every_table_has_a_row):
    for table in _tables(db_api):
        page = _rows(db_api, table["name"])
        hidden = set(table["hidden_by_default"])

        assert page["rows"], f"{table['name']}: the fixture should give every table a row"
        assert not hidden & set(page["columns"]), table["name"]
        assert page["columns"] == [c for c in table["columns"] if c not in hidden], table["name"]
        assert not [v for row in page["rows"] for v in row if isinstance(v, str) and UUID.match(v)], table["name"]
        assert "handle" not in page["columns"] and "content_hash" not in page["columns"]
        assert set(page["hidden_columns"]) == hidden


@pytest.mark.parametrize("ext", ["csv", "tsv"])
def test_every_export_hides_machine_ids_by_default(db_api, every_table_has_a_row, ext):
    for table in _tables(db_api):
        header, *rows = _export(db_api, table["name"], ext)

        assert header == [c for c in table["columns"] if c not in table["hidden_by_default"]], table["name"]
        assert not [v for row in rows for v in row if UUID.match(v)], table["name"]


def test_ids_show_brings_every_column_back(db_api, every_table_has_a_row):
    for table in _tables(db_api):
        assert _rows(db_api, table["name"], ids="show")["columns"] == table["columns"], table["name"]
        assert _export(db_api, table["name"], "csv", ids="show")[0] == table["columns"], table["name"]


def test_what_is_hidden_is_every_uuid_plus_handle_and_content_hash(db_api):
    hidden = {t["name"]: set(t["hidden_by_default"]) for t in _tables(db_api)}

    assert hidden["sequences"] == {"id", "handle", "run_id", "input_item_id"}
    assert hidden["structures"] == {"id", "handle", "sequence_id", "run_id", "input_item_id", "content_hash"}
    assert hidden["scores"] == {"id", "run_id", "sequence_id", "structure_id", "input_item_id"}
    assert hidden["run_input_parts"] == {"id", "input_id", "ref_id"}
    assert "model_endpoint" not in hidden["runs"]  # readable state stays visible
    assert {"storage_uri"}.isdisjoint(hidden["structures"])


def test_a_hidden_column_still_filters_and_sorts(db_api, every_table_has_a_row):
    run = every_table_has_a_row["run"]

    page = _rows(db_api, "sequences", filter=f"run_id:{run.id}", sort="-handle")

    assert "run_id" not in page["columns"]
    assert [dict(zip(page["columns"], r))["hid"] for r in page["rows"]] == [every_table_has_a_row["design"].hid]


def test_ids_takes_only_hide_or_show(db_api):
    assert db_api.get("/api/tables/public/runs/rows", params={"ids": "all"}).status_code == 422
