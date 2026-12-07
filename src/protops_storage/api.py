"""The `api` storage target: a client of the API, which holds the real store.

A GPU machine holds no storage credentials and no storage path (K8). With `STORAGE_TARGET=api` every
`put` / `get` / `delete` is an HTTPS call to the API with the run's token, and `url_for` is an API URL.
It implements the same four methods as the local and S3 stores, so no caller changes. `put` returns the
real store's own `storage_uri` (a key for the local store, `s3://bucket/key` for S3), which is what the DB keeps.

    STORAGE_TARGET=api PROTOPS_API_URL=http://api:8000 PROTOPS_API_TOKEN=prt1.…

The API lets a run token write only under `runs/<RUN-n>/`. Transient failures (connection errors, 502/503/504)
are retried a few times; everything else is raised as `ApiStorageError`, except a missing object, which is the
`StorageObjectNotFoundError` every store raises.
"""

import time
from collections.abc import Callable
from urllib.parse import quote

import httpx

from protops_config.config import StorageConfig
from protops_storage.backend import StorageObjectNotFoundError
from protops_storage.registry import register_backend
from protops_wire.errors import Unavailable
from protops_wire.token import TokenBox

PREFIX = "/api/v1/storage"
RETRY_STATUSES = (502, 503, 504)


class ApiStorageError(RuntimeError):
    """The API refused a storage call (`status` is its HTTP status)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class ApiStorageUnavailable(ApiStorageError, Unavailable):
    """The API could not be reached, or stayed busy (502/503/504), after the retries: worth waiting for."""


class ApiStorage:
    """Example:
        >>> store = ApiStorage("http://api:8000", token)
        >>> uri = store.put("runs/RUN-7/log.txt", b"hello", "text/plain")   # 'runs/RUN-7/log.txt'
        >>> store.get(uri)
        b'hello'
    """

    def __init__(self, base_url: str, token: "str | TokenBox", *, http: httpx.Client | None = None, timeout: float = 60.0,
                 retries: int = 3, sleep: Callable[[float], None] = time.sleep):
        self.base_url = base_url.rstrip("/")
        self._box = token if isinstance(token, TokenBox) else TokenBox(token)
        self._http = http or httpx.Client(timeout=timeout)
        self._retries, self._sleep = retries, sleep

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        response = self._request("PUT", f"{PREFIX}/objects/{quote(key, safe='/')}", content=data,
                                 headers={"Content-Type": content_type})
        return response.json()["uri"]

    def get(self, storage_uri: str) -> bytes:
        return self._request("GET", f"{PREFIX}/object", params={"uri": storage_uri}).content

    def delete(self, storage_uri: str) -> None:
        self._request("DELETE", f"{PREFIX}/object", params={"uri": storage_uri})

    def url_for(self, storage_uri: str) -> str:
        """The API URL of the object (it wants the same credentials as any call)."""
        return f"{self.base_url}{PREFIX}/object?uri={quote(storage_uri, safe='')}"

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._box.value}", **kwargs.pop("headers", {})}
        for attempt in range(1, self._retries + 1):
            try:
                response = self._http.request(method, self.base_url + path, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                if attempt == self._retries:
                    raise ApiStorageUnavailable(f"{method} {path}: the API is unreachable ({exc})") from None
            else:
                if response.status_code in RETRY_STATUSES and attempt == self._retries:
                    raise ApiStorageUnavailable(f"{method} {path} -> {response.status_code}: the API is busy",
                                                response.status_code)
                if response.status_code not in RETRY_STATUSES:
                    return self._checked(method, path, response)
            self._sleep(0.5 * 2 ** (attempt - 1))
        raise AssertionError("unreachable")

    @staticmethod
    def _checked(method: str, path: str, response: httpx.Response) -> httpx.Response:
        if response.status_code == 404 and method != "DELETE":
            raise StorageObjectNotFoundError(path)
        if response.status_code == 404 or response.is_success:   # a missing object is already deleted
            return response
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise ApiStorageError(f"{method} {path} -> {response.status_code}: {detail}", response.status_code)


register_backend("api", lambda config: ApiStorage(config.api_url, config.api_token))
