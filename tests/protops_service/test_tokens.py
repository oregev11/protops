"""Per-run tokens: sign, verify, rotate, expire, refresh, and the FastAPI dependency."""

import base64
import json
import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from protops_config.config import ApiAuthConfig
from protops_service import tokens
from protops_service.tokens import RunScope, TokenError, mint, refresh_if_due, run_scope, verify

RUN = uuid.uuid4()
CONFIG = ApiAuthConfig(secrets=("current-secret",), ttl_s=1000)
NOW = 1_700_000_000.0


def test_a_token_names_its_run_and_is_checked_by_signature():
    token = mint(RUN, CONFIG, now=NOW)
    assert token.startswith("prt1.") and verify(token, CONFIG, now=NOW + 1) == RUN


def damaged(signature: str) -> str:
    """The signature with its last two characters changed for sure (a fixed "AA" left it intact about 1 run in 256)."""
    return signature[:-2] + ("BB" if signature.endswith("AA") else "AA")


def test_a_damaged_signature_is_never_equal_to_the_real_one():
    for i in range(2000):   # the old fixed suffix collided with real signatures: cover many of them, not one random run
        signature = mint(uuid.UUID(int=i), CONFIG, now=NOW).split(".")[2]
        assert damaged(signature) != signature


def test_a_forged_or_altered_token_is_refused():
    token = mint(RUN, CONFIG, now=NOW)
    body, signature = token[5:].split(".")
    other = base64.urlsafe_b64encode(json.dumps({"v": 1, "typ": "run", "run": str(uuid.uuid4()), "iat": 0,
                                                  "exp": 9_999_999_999}).encode()).rstrip(b"=").decode()
    for bad in (f"prt1.{other}.{signature}",          # another run's payload under this signature
                f"prt1.{body}.{damaged(signature)}",   # a damaged signature
                token.replace("prt1.", "prt2."),
                "prt1.nope", "prt1.a.b.c", "garbage", ""):
        with pytest.raises(TokenError):
            verify(bad, CONFIG, now=NOW)


def test_a_token_signed_with_another_secret_is_refused():
    with pytest.raises(TokenError, match="bad signature"):
        verify(mint(RUN, ApiAuthConfig(secrets=("elsewhere",))), CONFIG)


def test_rotation_the_previous_secret_still_verifies_and_new_tokens_use_the_new_one():
    old = mint(RUN, ApiAuthConfig(secrets=("old-secret",), ttl_s=1000), now=NOW)
    rotating = ApiAuthConfig(secrets=("new-secret", "old-secret"), ttl_s=1000)
    assert verify(old, rotating, now=NOW) == RUN
    fresh = mint(RUN, rotating, now=NOW)
    assert verify(fresh, ApiAuthConfig(secrets=("new-secret",)), now=NOW) == RUN
    with pytest.raises(TokenError):
        verify(old, ApiAuthConfig(secrets=("new-secret",)), now=NOW)   # once the old secret is dropped


def test_a_token_expires():
    token = mint(RUN, CONFIG, now=NOW)
    assert verify(token, CONFIG, now=NOW + 999) == RUN
    with pytest.raises(TokenError, match="expired"):
        verify(token, CONFIG, now=NOW + 1000)


def test_without_a_secret_run_tokens_are_off():
    with pytest.raises(TokenError, match="not set"):
        mint(RUN, ApiAuthConfig())
    with pytest.raises(TokenError, match="off"):
        verify(mint(RUN, CONFIG), ApiAuthConfig())


def test_a_token_that_is_not_a_run_token_is_refused_even_when_correctly_signed():
    body = base64.urlsafe_b64encode(json.dumps({"v": 1, "typ": "user", "run": str(RUN), "iat": 0, "exp": 9_999_999_999},
                                              separators=(",", ":")).encode()).rstrip(b"=").decode()
    with pytest.raises(TokenError, match="not a run token"):
        verify(f"prt1.{body}.{tokens._sign('current-secret', body)}", CONFIG)


def test_a_fresh_token_is_offered_only_once_less_than_half_is_left():
    token = mint(RUN, CONFIG, now=NOW)                    # lives 1000 s
    assert refresh_if_due(token, CONFIG, now=NOW + 400) is None
    fresh = refresh_if_due(token, CONFIG, now=NOW + 600)
    assert fresh and verify(fresh, CONFIG, now=NOW + 600) == RUN
    assert verify(fresh, CONFIG, now=NOW + 1500) == RUN   # a full life from the refresh, not from the first mint


def test_config_reads_the_secrets_and_ttl_from_the_environment():
    config = ApiAuthConfig.from_env({"PROTOPS_TOKEN_SECRET": "a", "PROTOPS_TOKEN_SECRET_PREVIOUS": "b",
                                     "PROTOPS_RUN_TOKEN_TTL_S": "60"})
    assert config.secrets == ("a", "b") and config.ttl_s == 60
    assert ApiAuthConfig.from_env({}).secrets == () and ApiAuthConfig.from_env({}).ttl_s == 72 * 3600


def app_with(config: ApiAuthConfig) -> FastAPI:
    app = FastAPI()

    @app.get("/who")
    def who(scope: RunScope = Depends(run_scope)):
        return {"run": str(scope.run_id)}

    @app.get("/runs/{run_id}/x")
    def for_run(run_id: uuid.UUID, scope: RunScope = Depends(run_scope)):
        scope.check(run_id)
        return {"ok": True}

    app.dependency_overrides[tokens.get_auth_config] = lambda: config
    return app


def test_the_dependency_gives_the_route_the_tokens_run_or_a_401():
    client = TestClient(app_with(CONFIG))
    token = mint(RUN, CONFIG)
    assert client.get("/who", headers={"Authorization": f"Bearer {token}"}).json() == {"run": str(RUN)}
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}):
        denied = client.get("/who", headers=headers)
        assert denied.status_code == 401 and denied.headers["www-authenticate"] == "Bearer"


def test_a_token_for_one_run_is_a_403_on_another_runs_route():
    client = TestClient(app_with(CONFIG))
    headers = {"Authorization": f"Bearer {mint(RUN, CONFIG)}"}
    assert client.get(f"/runs/{RUN}/x", headers=headers).status_code == 200
    assert client.get(f"/runs/{uuid.uuid4()}/x", headers=headers).status_code == 403
