"""The `api` storage target as a client: auth header, URL shapes, retries and error mapping."""

import httpx
import pytest

from protops_storage import get_storage
from protops_storage.api import ApiStorage, ApiStorageError
from protops_storage.backend import StorageObjectNotFoundError
from protops_config.config import StorageConfig


def client(handler, **kwargs) -> tuple[ApiStorage, list[httpx.Request]]:
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    return ApiStorage("http://api:8000/", "prt1.tok.sig", http=httpx.Client(transport=httpx.MockTransport(record)),
                      sleep=lambda s: None, **kwargs), seen


def test_put_sends_the_bytes_with_the_token_and_returns_the_stores_own_uri():
    store, seen = client(lambda r: httpx.Response(200, json={"uri": "s3://bucket/runs/RUN-7/log.txt"}))
    assert store.put("runs/RUN-7/log.txt", b"hello", "text/plain") == "s3://bucket/runs/RUN-7/log.txt"
    request = seen[0]
    assert request.method == "PUT" and request.url.path == "/api/v1/storage/objects/runs/RUN-7/log.txt"
    assert request.content == b"hello" and request.headers["content-type"] == "text/plain"
    assert request.headers["authorization"] == "Bearer prt1.tok.sig"


def test_a_key_with_awkward_characters_is_quoted_but_keeps_its_slashes():
    store, seen = client(lambda r: httpx.Response(200, json={"uri": "x"}))
    store.put("runs/RUN-7/a b#c.txt", b"")
    assert seen[0].url.raw_path.decode() == "/api/v1/storage/objects/runs/RUN-7/a%20b%23c.txt"


def test_get_returns_the_bytes_and_a_missing_object_is_the_stores_not_found_error():
    store, _ = client(lambda r: httpx.Response(200, content=b"data") if "ok" in str(r.url) else httpx.Response(404))
    assert store.get("ok") == b"data"
    with pytest.raises(StorageObjectNotFoundError):
        store.get("gone")


def test_delete_treats_a_missing_object_as_deleted():
    store, seen = client(lambda r: httpx.Response(404))
    store.delete("runs/RUN-7/x")
    assert seen[0].method == "DELETE" and seen[0].url.params["uri"] == "runs/RUN-7/x"


@pytest.mark.parametrize("status, detail", [(401, "bad signature"), (403, "a run token may only use keys"), (413, "too big")])
def test_refusals_are_raised_with_the_servers_reason_and_status(status, detail):
    store, seen = client(lambda r: httpx.Response(status, json={"detail": detail}))
    with pytest.raises(ApiStorageError, match=detail) as raised:
        store.put("runs/RUN-7/x", b"")
    assert raised.value.status == status and len(seen) == 1   # a refusal is not retried


def test_a_busy_server_is_retried_then_succeeds():
    answers = [httpx.Response(503), httpx.Response(502), httpx.Response(200, json={"uri": "k"})]
    store, seen = client(lambda r: answers.pop(0))
    assert store.put("k", b"") == "k" and len(seen) == 3


def test_an_unreachable_server_is_an_error_after_the_retries():
    def down(request):
        raise httpx.ConnectError("refused")

    store, seen = client(down, retries=2)
    with pytest.raises(ApiStorageError, match="unreachable"):
        store.get("k")
    assert len(seen) == 2


def test_url_for_is_an_api_url_with_the_uri_quoted():
    store, _ = client(lambda r: httpx.Response(200))
    assert store.url_for("s3://bucket/runs/RUN-7/log.txt") == \
        "http://api:8000/api/v1/storage/object?uri=s3%3A%2F%2Fbucket%2Fruns%2FRUN-7%2Flog.txt"


def test_the_registry_builds_it_from_storage_target_api():
    store = get_storage(StorageConfig(target="api", api_url="http://api:8000", api_token="prt1.x.y"))
    assert isinstance(store, ApiStorage) and store.base_url == "http://api:8000"
