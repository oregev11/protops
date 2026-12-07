"""Unit tests for the `serve` role's API app."""

from fastapi.testclient import TestClient

from protops_app.api import app


def test_health_endpoint_returns_ok():
    client = TestClient(app)
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_version_endpoint_tells_the_code_and_registry_the_api_hands_out(monkeypatch):
    monkeypatch.setenv("PROTOPS_GIT_SHA", "625b82c3")
    monkeypatch.setenv("PROTOPS_REGISTRY", "r.example/ecr")
    monkeypatch.setenv("STORAGE_TARGET", "s3")
    monkeypatch.setenv("STORAGE_S3_BUCKET", "protops-storage-1")
    assert TestClient(app).get("/api/v1/version").json() == {"code": "625b82c3", "registry": "r.example/ecr", "storage": "s3://protops-storage-1"}


def test_version_endpoint_still_answers_without_storage_settings(monkeypatch):
    monkeypatch.delenv("STORAGE_TARGET", raising=False)
    assert TestClient(app).get("/api/v1/version").json()["storage"] is None


def test_starting_the_api_grants_the_restart_amnesty_and_survives_a_database_that_is_down(monkeypatch):
    import protops_app.api as api_module
    from fastapi.testclient import TestClient

    called = []
    monkeypatch.setattr(api_module, "get_session_factory", lambda: "factory")
    monkeypatch.setattr(api_module, "grant_amnesty", lambda factory: called.append(factory))
    with TestClient(api_module.app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
    assert called == ["factory"]

    def database_down(factory):
        raise ConnectionError("no database yet")

    monkeypatch.setattr(api_module, "grant_amnesty", database_down)
    with TestClient(api_module.app) as client:                  # the API still comes up
        assert client.get("/api/health").status_code == 200


def test_every_answer_carries_the_schema_this_apis_code_expects():
    from protops_db.schema_version import SCHEMA_HEADER, code_head

    assert TestClient(app).get("/api/health").headers[SCHEMA_HEADER] == code_head()
