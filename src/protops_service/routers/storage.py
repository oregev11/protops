"""Storage through the API: the only place that touches the store.

    PUT    /api/v1/storage/objects/{key}   raw bytes (Content-Type kept)   -> {"uri": …}
    GET    /api/v1/storage/object?uri=…    the bytes                       (404 if missing)
    DELETE /api/v1/storage/object?uri=…    idempotent                      -> 204

A **run token** (`Authorization: Bearer prt1.…`) may use only keys under `runs/<RUN-n>/` of its own run;
anything else is a 403. A **user** (the shared key, or a local-only server) is not restricted. `..` in a
key is refused, and so is a body over `PROTOPS_MAX_OBJECT_MB` (default 50), counted on the stream.
"""

import os

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from protops_catalog.api import get_session, get_storage_backend
from protops_config.apikey import RUN_TOKEN_PREFIX
from protops_config.config import ApiAuthConfig
from protops_db.models import Run
from protops_service.tokens import RunScope, TokenError, get_auth_config, verify
from protops_storage import StorageBackend, StorageObjectNotFoundError

router = APIRouter(prefix="/api/v1/storage")
DEFAULT_MAX_OBJECT_MB = 50


def max_object_bytes() -> int:
    return int(float(os.environ.get("PROTOPS_MAX_OBJECT_MB", DEFAULT_MAX_OBJECT_MB)) * 1024 * 1024)


def caller(request: Request, config: ApiAuthConfig = Depends(get_auth_config)) -> RunScope | None:
    """The run a run token names, or None for a user. A bad run token is a 401."""
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else ""
    if not token.startswith(RUN_TOKEN_PREFIX):
        return None
    try:
        return RunScope(verify(token, config), token)
    except TokenError as exc:
        raise HTTPException(status_code=401, detail=str(exc), headers={"WWW-Authenticate": "Bearer"}) from None


def key_of(uri: str) -> str | None:
    """The store key inside a `storage_uri`: itself for the local store, the part after the bucket for S3,
    None for an absolute legacy path (which names no key)."""
    if uri.startswith("s3://"):
        return uri.split("/", 3)[3] if uri.count("/") >= 3 else ""
    return None if uri.startswith("/") else uri


def authorize(scope: RunScope | None, key: str | None, session: Session) -> None:
    """400 for a key that escapes the store; for a run token, 403 unless the key is under its own run's prefix."""
    if key is not None and (not key or ".." in key.split("/")):
        raise HTTPException(status_code=400, detail="a storage key must be a non-empty path without '..'")
    if scope is None:
        return
    run = session.get(Run, scope.run_id)
    if run is None:
        raise HTTPException(status_code=403, detail="this token's run no longer exists")
    if key is None or not key.startswith(f"runs/{run.hid}/"):
        raise HTTPException(status_code=403, detail=f"a run token may only use keys under runs/{run.hid}/")


@router.put("/objects/{key:path}")
async def put_object(key: str, request: Request, scope: RunScope | None = Depends(caller),
                     storage: StorageBackend = Depends(get_storage_backend), session: Session = Depends(get_session)):
    authorize(scope, key, session)
    limit, body = max_object_bytes(), bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(status_code=413, detail=f"an object may be at most {limit // (1024 * 1024)} MiB")
    content_type = request.headers.get("content-type", "application/octet-stream")
    try:
        uri = await run_in_threadpool(storage.put, key, bytes(body), content_type)
    except ValueError as exc:   # a key the store refuses (it escapes its root)
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"uri": uri}


@router.get("/object")
def get_object(uri: str, scope: RunScope | None = Depends(caller),
               storage: StorageBackend = Depends(get_storage_backend), session: Session = Depends(get_session)):
    authorize(scope, key_of(uri), session)
    try:
        return Response(content=storage.get(uri), media_type="application/octet-stream")
    except StorageObjectNotFoundError:
        raise HTTPException(status_code=404, detail=f"no object {uri}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.delete("/object", status_code=204)
def delete_object(uri: str, scope: RunScope | None = Depends(caller),
                  storage: StorageBackend = Depends(get_storage_backend), session: Session = Depends(get_session)):
    authorize(scope, key_of(uri), session)
    try:
        storage.delete(uri)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return Response(status_code=204)
