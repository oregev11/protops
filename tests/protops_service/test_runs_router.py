"""Minting a run token: users only. Real DB for the run lookup."""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session
from protops_config.config import ApiAuthConfig
from protops_db.runs import create_run
from protops_service.routers.runs import router
from protops_service.tokens import get_auth_config, verify

pytestmark = pytest.mark.integration

CONFIG = ApiAuthConfig(secrets=("mint-secret",), ttl_s=1234)


@pytest.fixture
def api(db_session):
    run = create_run(db_session, model_name="m", model_version="1", task="score", params={})
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_auth_config] = lambda: CONFIG
    return TestClient(app), run


def test_a_user_gets_a_token_for_a_run_by_handle_or_uuid(api):
    client, run = api
    for ref in (run.hid, str(run.id)):
        body = client.post(f"/api/v1/runs/{ref}/runner-token").json()
        assert verify(body["token"], CONFIG) == run.id
        assert (body["run_id"], body["run_hid"], body["expires_in_s"]) == (str(run.id), run.hid, 1234)


def test_an_unknown_or_malformed_run_is_a_404(api):
    client, _ = api
    for ref in ("RUN-999999", str(uuid.uuid4()), "nonsense", "SEQ-1"):
        assert client.post(f"/api/v1/runs/{ref}/runner-token").status_code == 404


def test_a_run_token_cannot_mint_another(api):
    client, run = api
    token = client.post(f"/api/v1/runs/{run.hid}/runner-token").json()["token"]
    refused = client.post(f"/api/v1/runs/{run.hid}/runner-token", headers={"Authorization": f"Bearer {token}"})
    assert refused.status_code == 403


def test_without_a_token_secret_the_server_says_run_tokens_are_off(api):
    client, run = api
    client.app.dependency_overrides[get_auth_config] = lambda: ApiAuthConfig()
    off = client.post(f"/api/v1/runs/{run.hid}/runner-token")
    assert off.status_code == 503 and "PROTOPS_TOKEN_SECRET" in off.json()["detail"]
