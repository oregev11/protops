"""A run's structure files through the API: list by run and/or id, download one by handle. Real DB, local storage."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session, get_storage_backend
from protops_catalog.store import put_structure
from protops_config.config import ApiAuthConfig
from protops_db.models import SequenceRow
from protops_db.runs import create_run
from protops_service.routers.structures import router
from protops_service.tokens import get_auth_config, mint
from protops_storage.local import LocalStorage

pytestmark = pytest.mark.integration

CONFIG = ApiAuthConfig(secrets=("router-secret",))
PDB = "ATOM      1  N   MET A   1      11.104  13.207   2.100  1.00  0.00           N\nEND\n"


@pytest.fixture
def world(db_session, tmp_path):
    store = LocalStorage(str(tmp_path))
    run = create_run(db_session, model_name="m", model_version="1", task="generate", params={})
    other = create_run(db_session, model_name="m", model_version="1", task="generate", params={})
    empty = create_run(db_session, model_name="m", model_version="1", task="generate", params={})
    sequence = SequenceRow(sequence="MKT")
    db_session.add(sequence)
    a = put_structure(db_session, store, sequence, PDB, "pdb", run_id=run.id)
    b = put_structure(db_session, store, None, "data_x\n", "cif", run_id=run.id)
    c = put_structure(db_session, store, None, PDB, "pdb", run_id=other.id)
    imported = put_structure(db_session, store, None, PDB, "pdb")
    db_session.flush()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_storage_backend] = lambda: store
    app.dependency_overrides[get_auth_config] = lambda: CONFIG
    return type("W", (), dict(client=TestClient(app), store=store, run=run, other=other, empty=empty, a=a, b=b, c=c,
                              imported=imported, sequence=sequence))


def hids(reply):
    return [row["hid"] for row in reply.json()["structures"]]


def test_a_runs_structures_are_listed_by_handle_with_their_format_and_owner(world):
    reply = world.client.get("/api/v1/structures", params={"run": world.run.hid})
    assert reply.status_code == 200 and hids(reply) == [world.a.hid, world.b.hid] and reply.json()["missing"] == []
    assert reply.json()["structures"][0] == {"hid": world.a.hid, "format": "pdb", "run": world.run.hid, "sequence": world.sequence.hid}
    assert reply.json()["structures"][1]["format"] == "cif" and reply.json()["structures"][1]["sequence"] is None
    assert "storage" not in reply.text and "file://" not in reply.text    # never a uri or key


def test_ids_and_a_run_are_a_union_without_duplicates_and_unknown_ids_are_reported(world):
    reply = world.client.get("/api/v1/structures", params={"run": world.run.hid, "ids": f"{world.c.hid}, {world.a.hid},STR-99999,SEQ-1,nonsense"})
    assert hids(reply) == [world.a.hid, world.b.hid, world.c.hid]
    assert reply.json()["missing"] == ["STR-99999", "SEQ-1", "nonsense"]


def test_ids_alone_work_and_include_an_imported_structure(world):
    assert hids(world.client.get("/api/v1/structures", params={"ids": world.imported.hid})) == [world.imported.hid]


def test_a_run_without_structures_is_an_empty_list_and_an_unknown_run_is_404(world):
    assert world.client.get("/api/v1/structures", params={"run": world.empty.hid}).json() == {"structures": [], "missing": []}
    assert world.client.get("/api/v1/structures", params={"run": "RUN-99999"}).status_code == 404


def test_asking_for_nothing_is_a_422_not_every_structure(world):
    assert world.client.get("/api/v1/structures").status_code == 422


def test_a_structure_file_is_downloaded_as_stored_named_by_its_handle(world):
    pdb = world.client.get(f"/api/v1/structures/{world.a.hid}")
    assert pdb.content == PDB.encode() and pdb.headers["content-disposition"] == f'attachment; filename="{world.a.hid}.pdb"'
    cif = world.client.get(f"/api/v1/structures/{world.b.hid}")
    assert cif.content == b"data_x\n" and cif.headers["content-type"].startswith("chemical/x-mmcif")
    assert cif.headers["content-disposition"].endswith(f'{world.b.hid}.cif"')


def test_an_unknown_id_a_sequence_handle_and_a_file_gone_from_storage_are_404(world):
    for hid in ("STR-99999", "SEQ-1", "nonsense"):
        assert world.client.get(f"/api/v1/structures/{hid}").status_code == 404
    world.store.delete(world.a.storage_uri)
    reply = world.client.get(f"/api/v1/structures/{world.a.hid}")
    assert reply.status_code == 404 and "missing from storage" in reply.json()["detail"]


def test_a_run_token_cannot_use_this_user_surface(world):
    headers = {"Authorization": f"Bearer {mint(world.run.id, CONFIG)}"}
    assert world.client.get(f"/api/v1/structures/{world.a.hid}", headers=headers).status_code == 403
    assert world.client.get("/api/v1/structures", params={"run": world.run.hid}, headers=headers).status_code == 403
