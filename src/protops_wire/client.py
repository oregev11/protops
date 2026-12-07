"""`ApiClient`: the runner's HTTP connection to the server.

Every call carries `Authorization: Bearer <run token>` and `X-Protops-Protocol: <n>`. A connection
error or a 502/503/504 is retried with jittered exponential backoff (these are what an API restart or a
short outage look like); everything the server answers on purpose is mapped to a `protops_wire.errors`
exception and **not** retried: 401 `Unauthorized`, 403 `Forbidden`, 404 `NotFound`, 409 `Conflict`, 426
`ProtocolMismatch`, other 4xx `PortError`. After the last retry the failure is `Unavailable`. A replacement
token (the heartbeat reply carries one when the old is half used up) is swapped in with `set_token`.

    client = ApiClient("http://api:8000", token)
    client.call("POST", "/api/v1/runner/prepare", prepare_req, PrepareReply)
"""

import random
import time
from collections.abc import Callable
from typing import TypeVar

import httpx
from pydantic import BaseModel

from protops_wire import PROTOCOL_VERSION
from protops_wire.token import TokenBox
from protops_wire.errors import (
    Conflict, Forbidden, NotFound, PortError, ProtocolMismatch, Unauthorized, Unavailable,
)

T = TypeVar("T", bound=BaseModel)
RETRY_STATUSES = (502, 503, 504)
ERRORS = {401: Unauthorized, 403: Forbidden, 404: NotFound, 409: Conflict, 426: ProtocolMismatch}


class ApiClient:
    def __init__(self, base_url: str, token: "str | TokenBox", *, http: httpx.Client | None = None, retries: int = 4,
                 backoff_s: float = 0.5, sleep: Callable[[float], None] = time.sleep,
                 jitter: Callable[[], float] = random.random):
        self.base_url = base_url.rstrip("/")
        self._box = token if isinstance(token, TokenBox) else TokenBox(token)
        self._http = http or httpx.Client(timeout=httpx.Timeout(15.0, connect=3.0))
        self._retries, self._backoff_s, self._sleep, self._jitter = retries, backoff_s, sleep, jitter

    def set_token(self, token: str) -> None:
        self._box.value = token

    @property
    def token(self) -> str:
        return self._box.value

    def call(self, method: str, path: str, body: BaseModel | None = None, reply: type[T] | None = None) -> T | None:
        """One call: `body` as JSON, the answer parsed as `reply` (None when the route answers 204)."""
        response = self.request(method, path, json=None if body is None else body.model_dump(mode="json"))
        return reply.model_validate_json(response.content) if reply is not None else None

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._box.value}", "X-Protops-Protocol": str(PROTOCOL_VERSION),
                   **kwargs.pop("headers", {})}
        failure = ""
        for attempt in range(1, self._retries + 1):
            try:
                response = self._http.request(method, self.base_url + path, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                failure = f"{method} {path}: the server is unreachable ({exc})"
            else:
                if response.status_code not in RETRY_STATUSES:
                    return self._checked(method, path, response)
                failure = f"{method} {path}: the server answered {response.status_code}"
            if attempt < self._retries:
                self._sleep(self._backoff_s * 2 ** (attempt - 1) * (0.5 + self._jitter()))
        raise Unavailable(failure)

    @staticmethod
    def _checked(method: str, path: str, response: httpx.Response) -> httpx.Response:
        if response.is_success:
            return response
        try:
            detail = response.json().get("detail", response.text)
        except (ValueError, AttributeError):
            detail = response.text
        if response.status_code >= 500:
            raise PortError(f"{method} {path} -> {response.status_code}: {detail}")
        raise ERRORS.get(response.status_code, PortError)(f"{method} {path} -> {response.status_code}: {detail}")
