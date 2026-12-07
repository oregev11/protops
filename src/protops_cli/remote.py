"""The CLI's read commands against the API instead of the database.

With `PROTOPS_API_URL` set (and `PROTOPS_API_KEY` if the API has a key), `run status`, `run wait`, `run list`,
`run result`, `runners list`, `run cancel`, `runners stop` and `run shell` (where is it) ask the API for their finished text: a laptop needs no `DATABASE_URL` and no storage
settings to see how a run is going. The API answers with the same text the commands print from the database.
"""

import httpx

from protops_wire.hints import key_hint, old_api_message, route_missing


class CliApiError(RuntimeError):
    """The API refused or could not be reached; the message says what to do."""


class Remote:
    def __init__(self, url: str, key: str | None = None, http: httpx.Client | None = None):
        self.url, self._key, self._http = url.rstrip("/"), key, http or httpx.Client(timeout=60.0)

    @classmethod
    def from_env(cls, env: dict) -> "Remote | None":
        return cls(env["PROTOPS_API_URL"], env.get("PROTOPS_API_KEY")) if env.get("PROTOPS_API_URL") else None

    def get(self, path: str, **params) -> dict:
        """`GET path` as the user; a 404 is a `LookupError` (the CLI prints it as an error), the rest `CliApiError`."""
        return self._call("GET", path, params)

    def post(self, path: str, **params) -> dict:
        """`POST path` as the user (the arguments go in the query); answers as `get` does, and a 409 is a `ValueError`."""
        return self._call("POST", path, params)

    def post_json(self, path: str, body: dict) -> dict:
        """`POST path` with a JSON body; answers as `get` does (a 409 or 422 is a `ValueError`)."""
        return self._call("POST", path, {}, body)

    def post_file(self, path: str, filename: str, text: str, **params) -> dict:
        """`POST path` with `text` as the multipart `file` (an import); answers as `get` does (a 422 is a `ValueError`)."""
        return self._call("POST", path, params, files={"file": (filename, text.encode())})

    def get_bytes(self, path: str, **params) -> bytes:
        """`GET path` as the user, the answer's raw bytes (a structure file); errors as `get` does."""
        return self._send("GET", path, params).content

    def _call(self, method: str, path: str, params: dict, body: dict | None = None, files: dict | None = None) -> dict:
        return self._send(method, path, params, body, files).json()

    def _check_schema(self, response: httpx.Response) -> None:
        """Refuse an API whose database schema is not this CLI's. An API from before the header says nothing: pass."""
        from protops_db.schema_version import SCHEMA_HEADER, code_head, mismatch

        theirs = response.headers.get(SCHEMA_HEADER)
        problem = theirs and mismatch(theirs, code_head(), theirs_name=f"the API at {self.url}", ours_name="this CLI")
        if problem:
            raise CliApiError(problem)

    def _send(self, method: str, path: str, params: dict, body: dict | None = None, files: dict | None = None) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        params = {k: v for k, v in params.items() if v is not None}
        try:
            response = self._http.request(method, self.url + path, headers=headers, params=params, json=body, files=files)
        except httpx.TransportError as exc:
            raise CliApiError(f"can't reach the API at {self.url}: {exc}") from None
        self._check_schema(response)
        if response.is_success:
            return response
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        if route_missing(response.status_code, detail):
            raise CliApiError(old_api_message(self.url, path))
        if response.status_code == 404:
            raise LookupError(detail)
        if response.status_code in (409, 422):
            raise ValueError(detail)
        if response.status_code == 413:
            raise ValueError(f"the API refused the upload: {detail}")
        if response.status_code in (401, 403):
            raise CliApiError(key_hint(self.url, response.status_code, sent=bool(self._key)))
        raise CliApiError(f"the API at {self.url} answered {response.status_code}: {detail}")
