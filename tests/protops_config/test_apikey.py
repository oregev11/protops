"""API-key authentication: off when local, on for every request once a key is set."""

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_config.apikey import ApiKeyError, ApiKeys, protect, require_key_when_exposed

KEY = "k" * 32


def sample_app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/things")
    def things():
        return {"things": [1]}

    @app.get("/")
    def page():
        return {"page": True}

    @app.post("/api/things")
    def add():
        return {"added": True}

    return app


def test_keys_come_from_the_environment_current_and_previous():
    assert not ApiKeys.from_env({})
    assert ApiKeys.from_env({"PROTOPS_API_KEY": "new", "PROTOPS_API_KEY_PREVIOUS": "old"}).keys == ("new", "old")
    keys = ApiKeys(("new", "old"))
    assert keys.accepts("new") and keys.accepts("old") and not keys.accepts("newer") and not keys.accepts(None)


def test_local_only_mode_needs_no_key():
    client = TestClient(protect(sample_app(), ApiKeys()))
    assert client.get("/api/things").status_code == 200 and client.get("/").status_code == 200


def test_with_a_key_every_request_needs_it_except_health():
    client = TestClient(protect(sample_app(), ApiKeys((KEY,))))

    assert client.get("/api/health").status_code == 200                      # load balancers
    denied = client.get("/api/things")
    assert denied.status_code == 401 and denied.headers["www-authenticate"] == "Bearer"
    assert "API key is required" in denied.json()["detail"]
    assert client.post("/api/things").status_code == 401                      # writes too
    assert client.get("/").status_code == 401 and "?key=" in client.get("/").text   # the page says how to get in
    wrong = client.get("/api/things", headers={"Authorization": "Bearer wrong"})
    assert wrong.status_code == 401 and "not accepted" in wrong.json()["detail"] and "required" not in wrong.json()["detail"]
    assert client.get("/api/things", headers={"Authorization": f"Bearer {KEY}"}).json() == {"things": [1]}
    assert client.get("/api/things", headers={"X-API-Key": KEY}).status_code == 200
    assert client.post("/api/things", headers={"X-API-Key": KEY}).status_code == 200


def test_a_browser_opens_the_page_once_with_the_key_then_has_a_cookie():
    client = TestClient(protect(sample_app(), ApiKeys((KEY,))), follow_redirects=False)

    first = client.get(f"/?key={KEY}&tab=runs")

    assert first.status_code == 303 and first.headers["location"] == "/?tab=runs"      # the key leaves the URL
    cookie = first.headers["set-cookie"]
    assert "protops_key=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert client.get("/").status_code == 200                                          # the cookie is kept by the client
    assert TestClient(protect(sample_app(), ApiKeys((KEY,)))).get("/?key=wrong").status_code == 401


def test_a_rotated_out_key_works_until_it_is_dropped():
    client = TestClient(protect(sample_app(), ApiKeys(("new-key", "old-key"))))
    assert client.get("/api/things", headers={"X-API-Key": "old-key"}).status_code == 200
    assert TestClient(protect(sample_app(), ApiKeys(("new-key",)))).get(
        "/api/things", headers={"X-API-Key": "old-key"}).status_code == 401


@pytest.mark.parametrize("host, keys, exposed, ok", [
    ("127.0.0.1", ApiKeys(), False, True), ("localhost", ApiKeys(), False, True),
    ("0.0.0.0", ApiKeys(), False, False), ("10.0.0.5", ApiKeys(), False, False),
    ("127.0.0.1", ApiKeys(), True, False), ("0.0.0.0", ApiKeys((KEY,)), True, True),
])
def test_serving_beyond_this_machine_requires_a_key(host, keys, exposed, ok):
    if ok:
        require_key_when_exposed(host, keys, exposed)
    else:
        with pytest.raises(ApiKeyError, match="no API key is set: export PROTOPS_API_KEY"):
            require_key_when_exposed(host, keys, exposed)


def test_the_catalog_app_is_open_locally_guarded_with_a_key_and_wont_start_exposed_without_one(monkeypatch):
    from protops_app import api

    def load(**env):
        for name in ("PROTOPS_API_KEY", "PROTOPS_EXPOSED"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return importlib.reload(api).app

    try:
        assert TestClient(load()).get("/api/health").status_code == 200
        guarded = TestClient(load(PROTOPS_API_KEY=KEY))
        assert guarded.get("/api/health").status_code == 200
        assert guarded.get("/api/schema", headers={"X-API-Key": "nope"}).status_code == 401
        assert guarded.get("/").status_code == 401                                  # the web UI too
        with pytest.raises(ApiKeyError):
            load(PROTOPS_EXPOSED="1")
    finally:
        load()   # leave the module as the other tests expect it


# ---- run tokens: a runner's `Bearer prt1.…` passes on its routes only -------------


def runner_app() -> FastAPI:
    app = sample_app()

    @app.get("/api/v1/runner/run")
    def run():
        return {"run": 1}

    @app.put("/api/v1/storage/objects/{key:path}")
    def put(key: str):
        return {"key": key}

    @app.get("/api/v1/ping")
    def ping():
        return {"protocol": 1}

    return app


RUN_TOKEN = {"Authorization": "Bearer prt1.payload.signature"}


def test_a_run_token_passes_the_key_check_on_the_runner_and_storage_routes_only():
    client = TestClient(protect(runner_app(), ApiKeys((KEY,))))

    assert client.get("/api/v1/runner/run", headers=RUN_TOKEN).status_code == 200
    assert client.put("/api/v1/storage/objects/runs/RUN-7/log.txt", headers=RUN_TOKEN).json() == {"key": "runs/RUN-7/log.txt"}
    assert client.get("/api/things", headers=RUN_TOKEN).status_code == 401      # anywhere else it is a wrong key
    assert client.get("/", headers=RUN_TOKEN).status_code == 401
    assert client.get("/api/v1/runner/run").status_code == 401                 # no credential at all
    assert client.get("/api/v1/runner/run", headers={"Authorization": f"Bearer {KEY}"}).status_code == 200   # the key still does


def test_ping_is_open_like_health():
    client = TestClient(protect(runner_app(), ApiKeys((KEY,))))
    assert client.get("/api/v1/ping").status_code == 200 and client.get("/api/health").status_code == 200


def test_a_key_that_looks_like_a_run_token_is_refused_at_startup():
    with pytest.raises(ApiKeyError, match="prt1."):
        ApiKeys.from_env({"PROTOPS_API_KEY": "prt1.something"})
    with pytest.raises(ApiKeyError):
        ApiKeys.from_env({"PROTOPS_API_KEY": "fine", "PROTOPS_API_KEY_PREVIOUS": "prt1.old"})
