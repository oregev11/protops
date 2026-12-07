"""A storage backend that waits out a short outage of the API instead of failing.

Wraps `ApiStorage`: a call that finds the API unreachable is repeated, as `protops_wire.patient.PatientPort`
does for the port. Only "unreachable" is waited for; a refusal (401, 403, 413) or a missing object is raised at once.
"""

from typing import Any

from protops_wire.patient import call_patiently


class PatientStorage:
    def __init__(self, inner: Any, **patience):
        self._inner, self._patience = inner, patience

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        return call_patiently(lambda: self._inner.put(key, data, content_type), what=f"put {key}", **self._patience)

    def get(self, storage_uri: str) -> bytes:
        return call_patiently(lambda: self._inner.get(storage_uri), what=f"get {storage_uri}", **self._patience)

    def delete(self, storage_uri: str) -> None:
        call_patiently(lambda: self._inner.delete(storage_uri), what=f"delete {storage_uri}", **self._patience)

    def url_for(self, storage_uri: str) -> str:
        return self._inner.url_for(storage_uri)
