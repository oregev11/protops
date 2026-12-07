"""StorageBackend contract — put/get/delete/url_for.

Exactly two stores implement this: local filesystem and AWS S3,
plus one proxy, `ApiStorage` (`STORAGE_TARGET=api`), which forwards to the API
that holds the real store. Nothing above this module ever branches on which
target is in play — including on error handling, which is why
`StorageObjectNotFoundError` is target-agnostic too.
"""

from typing import Protocol, runtime_checkable


class StorageObjectNotFoundError(Exception):
    """Raised by any target's `get()` when `storage_uri` doesn't exist."""


@runtime_checkable
class StorageBackend(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> str:
        """Write `data` under `key`, return its storage_uri."""
        ...

    def get(self, storage_uri: str) -> bytes:
        """Read back the bytes written at `storage_uri`."""
        ...

    def delete(self, storage_uri: str) -> None:
        """Remove the object. Idempotent — a missing object is not an error."""
        ...

    def url_for(self, storage_uri: str) -> str:
        """A usable URL/path for `storage_uri`."""
        ...
