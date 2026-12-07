"""Per-run tokens: the only credential a GPU machine holds.

A token says "this bearer may act for run R until time T" and nothing else, so a stolen one cannot
touch another run, the catalog or the user-level routes. Stateless: the API signs it with
`PROTOPS_TOKEN_SECRET` and checks the signature, so there is no token table to keep in sync.

    prt1.<base64url(payload)>.<base64url(HMAC-SHA256(payload))>
    payload = {"v": 1, "typ": "run", "run": "<run uuid>", "iat": <epoch s>, "exp": <epoch s>}

`mint` signs with the first secret; `verify` accepts any configured secret (rotation) and returns the run
id, or raises `TokenError` with a reason. `refresh_if_due` gives a runner a fresh token once less than half of
the old one's life is left. `run_scope` is the FastAPI dependency the runner and storage routes use.

Example:
    >>> token = mint(run_id, ApiAuthConfig(secrets=("s3cret",)))
    >>> verify(token, ApiAuthConfig(secrets=("s3cret",))) == run_id
    True
"""

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from protops_config.apikey import RUN_TOKEN_PREFIX
from protops_config.config import ApiAuthConfig

VERSION = 1


class TokenError(ValueError):
    """The token is missing, malformed, forged, expired or not a run token. The message says which."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(secret: str, body: str) -> str:
    return _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())


def mint(run_id: uuid.UUID, config: ApiAuthConfig, *, now: float | None = None, ttl_s: float | None = None) -> str:
    """A token for `run_id`, signed with the current secret and valid for `ttl_s` (default: the config's)."""
    if not config.secrets:
        raise TokenError("PROTOPS_TOKEN_SECRET is not set: run tokens are off")
    issued = int(time.time() if now is None else now)
    payload = {"v": VERSION, "typ": "run", "run": str(run_id), "iat": issued, "exp": issued + int(ttl_s or config.ttl_s)}
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    return f"{RUN_TOKEN_PREFIX}{body}.{_sign(config.secrets[0], body)}"


def _payload(token: str, config: ApiAuthConfig) -> dict:
    if not config.secrets:
        raise TokenError("run tokens are off on this server (PROTOPS_TOKEN_SECRET is not set)")
    if not token.startswith(RUN_TOKEN_PREFIX):
        raise TokenError("not a run token")
    try:
        body, signature = token[len(RUN_TOKEN_PREFIX):].split(".")
    except ValueError:
        raise TokenError("malformed run token") from None
    if not any(hmac.compare_digest(signature, _sign(secret, body)) for secret in config.secrets):
        raise TokenError("bad signature")
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        raise TokenError("malformed run token") from None
    if not isinstance(payload, dict) or payload.get("v") != VERSION or payload.get("typ") != "run":
        raise TokenError("not a run token of this version")
    return payload


def verify(token: str, config: ApiAuthConfig, *, now: float | None = None) -> uuid.UUID:
    """The run this token is for. Raises `TokenError` unless it is genuine, of this version, and unexpired."""
    payload = _payload(token, config)
    if (time.time() if now is None else now) >= payload["exp"]:
        raise TokenError("run token expired")
    try:
        return uuid.UUID(payload["run"])
    except (KeyError, ValueError):
        raise TokenError("malformed run token") from None


def refresh_if_due(token: str, config: ApiAuthConfig, *, now: float | None = None) -> str | None:
    """A fresh token for the same run when less than half of this one's life is left, else None. A runner
    asks with every heartbeat, so a run that lasts longer than the TTL keeps a valid token."""
    payload = _payload(token, config)
    current = time.time() if now is None else now
    life = payload["exp"] - payload["iat"]
    if payload["exp"] - current >= life / 2:
        return None
    return mint(uuid.UUID(payload["run"]), config, now=current, ttl_s=life)


@dataclass(frozen=True)
class RunScope:
    """What a verified token allows: acting for `run_id`."""

    run_id: uuid.UUID
    token: str

    def check(self, run_id: uuid.UUID) -> None:
        """403 unless this token is for `run_id`."""
        if run_id != self.run_id:
            raise HTTPException(status_code=403, detail="this token is for another run")


def get_auth_config() -> ApiAuthConfig:
    """The API's token settings (a dependency, so tests can replace it)."""
    return ApiAuthConfig.from_env()


def run_scope(request: Request, config: ApiAuthConfig = Depends(get_auth_config)) -> RunScope:
    """FastAPI dependency: the run the request's `Authorization: Bearer prt1.…` token is for, or 401."""
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else ""
    try:
        return RunScope(verify(token, config), token)
    except TokenError as exc:
        raise HTTPException(status_code=401, detail=str(exc), headers={"WWW-Authenticate": "Bearer"}) from None
