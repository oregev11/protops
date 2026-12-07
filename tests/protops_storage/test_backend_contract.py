"""Shared, target-parametrized StorageBackend contract tests.

Same put/get/delete/url_for cases run against every registered target
— proves the local and S3 backends are actually interchangeable behind
the StorageBackend Protocol, not just similarly named.
"""

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

from protops_catalog.api import get_session, get_storage_backend
from protops_service.routers.storage import router as storage_router
from protops_storage.api import ApiStorage
from protops_storage.backend import StorageObjectNotFoundError
from protops_storage.local import LocalStorage
from protops_storage.s3 import S3Storage


def api_backend(tmp_path) -> ApiStorage:
    """The `api` target against the real storage router (in-process), in front of a local store, as a user."""
    app = FastAPI()
    app.include_router(storage_router)
    store = LocalStorage(str(tmp_path / "storage"))
    app.dependency_overrides[get_storage_backend] = lambda: store
    app.dependency_overrides[get_session] = lambda: None   # a user is not restricted, so no DB lookup
    return ApiStorage("http://testserver", "a-user-key", http=TestClient(app))


@pytest.fixture(params=["local", "s3", "api"])
def backend(request, tmp_path, monkeypatch):
    if request.param == "local":
        return LocalStorage(str(tmp_path / "storage"))
    if request.param == "api":
        return api_backend(tmp_path)

    # s3 — moto mocks the whole AWS API in-process, no real network/cost.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    mock = mock_aws()
    mock.start()
    request.addfinalizer(mock.stop)
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="protops-test-bucket")
    return S3Storage("protops-test-bucket", region="us-east-1")


def test_put_get_round_trip_returns_identical_bytes(backend):
    payload = b"some binary structure content \x00\x01\x02"
    uri = backend.put("structures/abc.pdb", payload, "chemical/x-pdb")
    assert backend.get(uri) == payload


def test_delete_removes_the_object(backend):
    uri = backend.put("structures/to-delete.pdb", b"data", "chemical/x-pdb")
    backend.delete(uri)
    with pytest.raises(StorageObjectNotFoundError):
        backend.get(uri)


def test_delete_is_idempotent(backend):
    uri = backend.put("structures/double-delete.pdb", b"data", "chemical/x-pdb")
    backend.delete(uri)
    backend.delete(uri)  # must not raise


def test_url_for_returns_a_usable_scheme_qualified_string(backend):
    uri = backend.put("structures/viewable.pdb", b"data", "chemical/x-pdb")
    url = backend.url_for(uri)
    assert isinstance(url, str) and "://" in url
