"""The body cap on the runner's routes."""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from protops_service.limits import BodyLimitMiddleware, max_body_bytes


def app() -> FastAPI:
    app = FastAPI()

    @app.post("/api/v1/runner/x")
    async def runner(request: Request):
        return {"size": len(await request.body())}

    @app.post("/api/other")
    async def other(request: Request):
        return {"size": len(await request.body())}

    app.add_middleware(BodyLimitMiddleware)
    return app


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setenv("PROTOPS_MAX_BODY_MB", "0.001")   # about 1 KB


def test_the_default_cap_is_64_mib(monkeypatch):
    monkeypatch.delenv("PROTOPS_MAX_BODY_MB", raising=False)
    assert max_body_bytes() == 64 * 1024 * 1024


def test_a_body_under_the_cap_passes_and_one_over_it_is_a_413_on_the_runner_routes(small):
    client = TestClient(app())
    assert client.post("/api/v1/runner/x", content=b"x" * 500).json() == {"size": 500}
    refused = client.post("/api/v1/runner/x", content=b"x" * 5000)
    assert refused.status_code == 413 and "at most" in refused.json()["detail"]


def test_a_body_sent_in_chunks_with_no_length_is_counted_as_it_arrives(small):
    def chunks():
        for _ in range(20):
            yield b"x" * 500

    assert TestClient(app()).post("/api/v1/runner/x", content=chunks()).status_code == 413


def test_other_routes_are_not_capped_here(small):
    assert TestClient(app()).post("/api/other", content=b"x" * 5000).json() == {"size": 5000}
