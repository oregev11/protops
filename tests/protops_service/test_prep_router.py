"""`POST /api/v1/runs/prep`: what bleaching would do to these inputs, and nothing kept. Real Postgres."""

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session, get_storage_backend
from protops_config.config import ApiAuthConfig
from protops_db.models import SequenceRow, Structure
from protops_service.routers.runner import install_error_handlers
from protops_service.routers.runs import router
from protops_service.tokens import get_auth_config, mint
from protops_storage.local import LocalStorage

pytestmark = pytest.mark.integration

MIXED_PDB = (Path(__file__).resolve().parents[1] / "protops_prep" / "fixtures" / "mixed.pdb").read_text()
META_WITH_RECIPE = {"name": "esm-if", "version": "1", "tasks": ["generate"], "contract_version": 2,
                    "prep": [{"step": "drop_water"}]}
META_PLAIN = {"name": "m", "version": "1", "tasks": ["score"], "contract_version": 2, "prep": []}


@pytest.fixture
def storage_dir(tmp_path):
    return tmp_path / "storage"


@pytest.fixture
def api(db_session, storage_dir):
    storage_dir.mkdir()
    app = FastAPI()
    app.include_router(router)
    install_error_handlers(app)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_storage_backend] = lambda: LocalStorage(storage_dir)
    app.dependency_overrides[get_auth_config] = lambda: ApiAuthConfig(secrets=("prep",))
    return TestClient(app)


def kept(db_session, storage_dir):
    return (db_session.query(SequenceRow).count(), db_session.query(Structure).count(), sorted(p.name for p in storage_dir.rglob("*") if p.is_file()))


def test_prep_says_what_would_be_sent_and_keeps_nothing_even_for_imported_files(api, db_session, storage_dir):
    before = kept(db_session, storage_dir)
    body = dict(model="mock", metadata=META_PLAIN, sequences="in.fasta", structures="mixed.pdb",
                files={"in.fasta": ">a\nMKTAYIAK\n>b\nGGGSSS\n", "mixed.pdb": MIXED_PDB})
    reply = api.post("/api/v1/runs/prep", json={**body, "metadata": META_WITH_RECIPE, "model": "esm-if"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["text"].startswith("recipe: drop_water") and "removed" in reply.json()["text"] and "would be sent" in reply.json()["text"]
    assert kept(db_session, storage_dir) == before   # no sequence, no structure, no stored file


def test_an_endpoint_prep_uses_the_metadata_the_cli_sent(api):
    reply = api.post("/api/v1/runs/prep", json=dict(model_endpoint="http://m:8001", metadata=META_PLAIN, sequences="seq:MKT"))
    assert reply.status_code == 200 and reply.json()["text"].startswith("recipe: strip_gaps")


def test_a_prep_that_cannot_be_answered_is_a_422_with_the_reason(api):
    missing = api.post("/api/v1/runs/prep", json=dict(model="m", metadata=META_PLAIN, sequences="in.fasta"))
    assert missing.status_code == 422 and "the CLI didn't send this file" in missing.json()["detail"]
    neither = api.post("/api/v1/runs/prep", json=dict(metadata=META_PLAIN, sequences="seq:MKT"))
    assert neither.status_code == 422 and "exactly one of --model or --model-endpoint" in neither.json()["detail"]


def test_a_run_token_cannot_ask_for_a_prep(api):
    token = mint(uuid.uuid4(), ApiAuthConfig(secrets=("prep",)))
    reply = api.post("/api/v1/runs/prep", json=dict(model="m", metadata=META_PLAIN), headers={"Authorization": f"Bearer {token}"})
    assert reply.status_code in (401, 403)
