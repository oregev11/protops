"""API-key authentication for the web surfaces.

Local use needs no key. Once protops is reachable beyond this machine, **one shared key** guards the catalog
API and UI (`serve`, Workloads page included), set and rotated with env vars, no login system:

    PROTOPS_API_KEY=<long random>            # required on every request when set
    PROTOPS_API_KEY_PREVIOUS=<old key>       # rotation: accepted too, until you drop it
    PROTOPS_EXPOSED=1                        # "this is reachable from outside": `serve` refuses to start without a key

A client sends `Authorization: Bearer <key>` or `X-API-Key: <key>`. A browser opens `https://host/?key=<key>` once:
the key goes into an HttpOnly, SameSite=Strict cookie and the URL is cleaned. `/api/health` stays open (load balancers).

    app = protect(app, ApiKeys.from_env())   # no keys: the app is returned unchanged (local-only mode)
    require_key_when_exposed("0.0.0.0", ApiKeys.from_env())   # → ApiKeyError("… set PROTOPS_API_KEY")
"""

import hmac
import os
from dataclasses import dataclass
from urllib.parse import urlencode

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

COOKIE = "protops_key"
OPEN_PATHS = ("/api/health", "/api/v1/ping")
# A runner on a GPU machine holds a per-run token, not the shared key: `Bearer prt1.…`
# passes this middleware on the runner and storage routes only, where the route itself checks the token
# (`protops_service.tokens`). Anywhere else a run token is just a wrong key.
RUN_TOKEN_PREFIX = "prt1."
RUN_TOKEN_PATHS = ("/api/v1/runner", "/api/v1/storage")
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class ApiKeyError(RuntimeError):
    """The server would be reachable from outside without a key."""


@dataclass(frozen=True)
class ApiKeys:
    """The keys that open the server (the current one, and the one being rotated out)."""

    keys: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: dict = os.environ) -> "ApiKeys":
        keys = tuple(key for key in (env.get("PROTOPS_API_KEY"), env.get("PROTOPS_API_KEY_PREVIOUS")) if key)
        if any(key.startswith(RUN_TOKEN_PREFIX) for key in keys):
            raise ApiKeyError(f"an API key cannot start with {RUN_TOKEN_PREFIX!r}: that prefix marks run tokens")
        return cls(keys)

    def __bool__(self) -> bool:
        return bool(self.keys)

    def accepts(self, candidate: str | None) -> bool:
        """Constant-time, so a wrong key can't be found out byte by byte.

        Example:
            >>> ApiKeys(("s3cret",)).accepts("s3cret"), ApiKeys(("s3cret",)).accepts("guess"), ApiKeys().accepts("")
            (True, False, False)
        """
        return bool(candidate) and any(hmac.compare_digest(candidate.encode(), key.encode()) for key in self.keys)


def require_key_when_exposed(host: str, keys: ApiKeys, exposed: bool = False) -> None:
    """Refuse to serve beyond this machine without a key: `host` is not loopback (or `PROTOPS_EXPOSED=1`) and no
    `PROTOPS_API_KEY` is set."""
    if keys or (host in LOOPBACK and not exposed):
        return
    raise ApiKeyError(f"serving on {host} reaches beyond this machine, and no API key is set: export "
                      "PROTOPS_API_KEY=<a long random string> (or bind 127.0.0.1)")


class ApiKeyMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, keys: ApiKeys):
        super().__init__(app)
        self.keys = keys

    async def dispatch(self, request: Request, call_next):
        if request.url.path in OPEN_PATHS:
            return await call_next(request)
        header = request.headers.get("authorization", "")
        bearer = header[7:] if header.lower().startswith("bearer ") else None
        if bearer and bearer.startswith(RUN_TOKEN_PREFIX) and request.url.path.startswith(RUN_TOKEN_PATHS):
            return await call_next(request)   # the route verifies the run token itself
        if self.keys.accepts(request.headers.get("x-api-key") or bearer or request.cookies.get(COOKIE)):
            return await call_next(request)
        key = request.query_params.get("key")
        if request.method == "GET" and self.keys.accepts(key):   # a browser's first visit: keep it, drop it from the URL
            rest = [(k, v) for k, v in request.query_params.multi_items() if k != "key"]
            response = RedirectResponse(request.url.path + (f"?{urlencode(rest)}" if rest else ""), status_code=303)
            response.set_cookie(COOKIE, key, httponly=True, samesite="strict", secure=request.url.scheme == "https")
            return response
        if request.url.path.startswith("/api/"):
            sent = request.headers.get("x-api-key") or bearer or request.cookies.get(COOKIE)
            detail = ("that API key is not accepted by this API: a hub's key changes when it is created again, load the current one"
                      if sent else "an API key is required: Authorization: Bearer <key> or X-API-Key")
            return JSONResponse({"detail": detail}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return HTMLResponse("<h1>protops</h1><p>An API key is required. Open this page once as <code>/?key=&lt;your key&gt;</code>.</p>",
                            status_code=401)


def protect(app, keys: ApiKeys):
    """`app` with the key required on every request; unchanged when there is no key (local-only mode)."""
    if keys:
        app.add_middleware(ApiKeyMiddleware, keys=keys)
    return app
