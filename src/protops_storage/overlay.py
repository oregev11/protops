"""`OverlayStorage`: writes to one backend, reads through to another.

**Not a storage target.** protops has exactly two — local filesystem and AWS S3 — and
this is neither: it composes two of them and is never registered under a name, so it can't be
selected with `STORAGE_TARGET`. A caller builds one deliberately when it needs writes and reads
to go to different places.

The one caller today is `protops run prep`, which imports a `.pdb` given on the command line
into a scratch directory it throws away, but must still read structures already in the catalog.
That worked by accident while a local `storage_uri` was an absolute path; now it is a key
resolved against its own root (`protops_storage.local`), so the two roots have to be named.

Example:
    >>> storage = OverlayStorage(LocalStorage(scratch), catalog)
    >>> storage.put("structures/STR-8.pdb", pdb, "chemical/x-pdb")   # lands in the scratch dir
    'structures/STR-8.pdb'
    >>> storage.get("structures/STR-7.pdb")                          # falls through to the catalog
    b'HEADER …'
"""

from dataclasses import dataclass

from protops_storage.backend import StorageBackend, StorageObjectNotFoundError


@dataclass
class OverlayStorage:
    """Writes go to `scratch`; reads try it first, then `base`. Deletes only touch `scratch`,
    so an overlay can never remove something it didn't write."""

    scratch: StorageBackend
    base: StorageBackend

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        return self.scratch.put(key, data, content_type)

    def get(self, storage_uri: str) -> bytes:
        try:
            return self.scratch.get(storage_uri)
        except StorageObjectNotFoundError:
            return self.base.get(storage_uri)

    def delete(self, storage_uri: str) -> None:
        self.scratch.delete(storage_uri)

    def url_for(self, storage_uri: str) -> str:
        return self.scratch.url_for(storage_uri)
