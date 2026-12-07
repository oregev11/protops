"""Storage through the API: scoping by run, size cap, errors. Real DB for the run lookup."""

import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from protops_catalog.api import get_session, get_storage_backend
from protops_config.config import ApiAuthConfig
from protops_db.runs import create_run
from protops_service.routers import storage as storage_module
from protops_service.routers.storage import authorize, key_of, router
from protops_service.tokens import get_auth_config, mint
from protops_storage.local import LocalStorage

pytestmark = pytest.mark.integration

CONFIG = ApiAuthConfig(secrets=("router-secret",))


@pytest.fixture
def world(db_session, tmp_path):
    run = create_run(db_session, model_name="m", model_version="1", task="score", params={})
    other = create_run(db_session, model_name="m", model_version="1", task="score", params={})
    app = FastAPI()
    app.include_router(router)
    store = LocalStorage(str(tmp_path))
    app.dependency_overrides[get_storage_backend] = lambda: store
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_auth_config] = lambda: CONFIG
    headers = {"Authorization": f"Bearer {mint(run.id, CONFIG)}"}
    return type("W", (), dict(client=TestClient(app), store=store, run=run, other=other, headers=headers))


def put(world, key, data=b"x", **kw):
    return world.client.put(f"/api/v1/storage/objects/{key}", content=data, **kw)


def test_a_run_token_writes_reads_and_deletes_under_its_own_runs_prefix(world):
    key = f"runs/{world.run.hid}/log.txt"
    stored = put(world, key, b"hello", headers={**world.headers, "Content-Type": "text/plain"})
    assert stored.status_code == 200 and stored.json() == {"uri": key}
    assert world.client.get("/api/v1/storage/object", params={"uri": key}, headers=world.headers).content == b"hello"
    assert world.client.delete("/api/v1/storage/object", params={"uri": key}, headers=world.headers).status_code == 204
    assert world.client.get("/api/v1/storage/object", params={"uri": key}, headers=world.headers).status_code == 404


@pytest.mark.parametrize("key", ["runs/{other}/log.txt", "structures/STR-1.pdb", "reachability/x", "runs/RUN-999999/x"])
def test_a_run_token_cannot_touch_anything_outside_its_runs_prefix(world, key):
    key = key.format(other=world.other.hid)
    assert put(world, key, headers=world.headers).status_code == 403
    assert world.client.get("/api/v1/storage/object", params={"uri": key}, headers=world.headers).status_code == 403
    assert world.client.delete("/api/v1/storage/object", params={"uri": key}, headers=world.headers).status_code == 403
    assert not (world.store._root / key).exists()


def test_s3_style_uris_are_checked_by_their_key_and_absolute_paths_are_refused(world):
    ok = f"s3://bucket/runs/{world.run.hid}/x"
    assert key_of(ok) == f"runs/{world.run.hid}/x" and key_of("/etc/passwd") is None and key_of("local/key") == "local/key"
    for uri in (f"s3://bucket/runs/{world.other.hid}/x", "/etc/passwd"):
        assert world.client.get("/api/v1/storage/object", params={"uri": uri}, headers=world.headers).status_code == 403
    assert world.client.get("/api/v1/storage/object", params={"uri": "s3://bucket"}, headers=world.headers).status_code == 400


def test_dot_dot_in_a_key_is_refused_for_everyone(world):
    assert put(world, f"runs/{world.run.hid}/../../x", headers=world.headers).status_code in (400, 403)
    assert world.client.get("/api/v1/storage/object", params={"uri": "a/../b"}).status_code == 400   # a user, no token
    with pytest.raises(HTTPException) as refused:   # an HTTP client folds '..' out of a path, so check the guard itself
        authorize(None, "a/../../escape", None)
    assert refused.value.status_code == 400


def test_a_user_without_a_run_token_may_use_any_key(world):
    assert put(world, "structures/STR-1.pdb", b"pdb").json() == {"uri": "structures/STR-1.pdb"}
    assert world.client.get("/api/v1/storage/object", params={"uri": "structures/STR-1.pdb"}).content == b"pdb"


def test_a_bad_or_foreign_run_token_is_a_401(world):
    for bad in ("Bearer prt1.nope.nope", f"Bearer {mint(world.run.id, ApiAuthConfig(secrets=('elsewhere',)))}"):
        assert put(world, f"runs/{world.run.hid}/x", headers={"Authorization": bad}).status_code == 401


def test_an_object_over_the_cap_is_a_413_and_nothing_is_stored(world, monkeypatch):
    monkeypatch.setenv("PROTOPS_MAX_OBJECT_MB", "0.001")   # about 1 KB
    key = f"runs/{world.run.hid}/big"
    assert put(world, key, b"x" * 100, headers=world.headers).status_code == 200
    assert put(world, key + "2", b"x" * 5000, headers=world.headers).status_code == 413
    assert not (world.store._root / (key + "2")).exists()
    assert storage_module.max_object_bytes() == int(0.001 * 1024 * 1024)


def test_getting_a_missing_object_is_a_404_and_deleting_one_is_fine(world):
    key = f"runs/{world.run.hid}/nothing"
    assert world.client.get("/api/v1/storage/object", params={"uri": key}, headers=world.headers).status_code == 404
    assert world.client.delete("/api/v1/storage/object", params={"uri": key}, headers=world.headers).status_code == 204


def test_a_token_whose_run_is_gone_is_a_403(world):
    ghost = {"Authorization": f"Bearer {mint(uuid.uuid4(), CONFIG)}"}
    assert put(world, "runs/RUN-1/x", headers=ghost).status_code == 403
