"""Local filesystem StorageBackend target — the local-first default.

`put` returns the **key**, not an absolute path. A `storage_uri` is opaque to its
callers — only the backend that wrote it interprets it — and keeping it root-relative is what
lets two processes with different roots share one store: the API container sees the files at
`/data/protops-storage` while the CLI sees them at `./data/storage`, and a row written by
either is readable by the other. An absolute path pinned every row to whichever process
happened to write it, so a structure uploaded in the UI was unreadable from the CLI.

(`S3Storage` keeps absolute `s3://bucket/key` URIs: a bucket has the same name everywhere, so
there is no equivalent split to avoid.)
"""

import os
import uuid
from pathlib import Path

from protops_storage.backend import StorageObjectNotFoundError
from protops_storage.registry import register_backend


class LocalStorage:
    def __init__(self, root: str):
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        """Write `key` under the root; returns `key`, which `get`/`delete`/`url_for` take back."""
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside it and renamed over it: a reader (`run logs`, `run result`) sees the old object or the new
        # one, never a file that was just emptied and is half-written. (The run log is rewritten every few seconds.)
        scratch = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            scratch.write_bytes(data)
            os.replace(scratch, path)
        finally:
            scratch.unlink(missing_ok=True)
        return key

    def get(self, storage_uri: str) -> bytes:
        path = self._path(storage_uri)
        if not path.exists():
            raise StorageObjectNotFoundError(storage_uri)
        return path.read_bytes()

    def delete(self, storage_uri: str) -> None:
        self._path(storage_uri).unlink(missing_ok=True)

    def url_for(self, storage_uri: str) -> str:
        return f"file://{self._path(storage_uri)}"

    def _path(self, key: str) -> Path:
        """The file `key` names inside this root.

        An absolute key is used as-is: rows written in older versions stored the writing
        process's own path, and still resolve for anyone who can see it.
        """
        if Path(key).is_absolute():
            return Path(key)
        path = (self._root / key).resolve()
        if self._root.resolve() not in path.parents:
            raise ValueError(f"key {key!r} escapes the storage root")
        return path


register_backend("local", lambda config: LocalStorage(config.local_path))
