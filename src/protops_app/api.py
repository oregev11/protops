"""The `serve` role's app: the browser's way into the catalog.

How a request reaches the web page (port 8000 -> index.html)::

    browser -> localhost:8000 -> container :8000 -> uvicorn -> `app` (this file) -> StaticFiles -> index.html
               docker-compose    entrypoint.py        `protops_app.api:app`         mount at "/"    static/
               "8000:8000"       uvicorn.run(...      is the object below
                                 port=8000)

- The port number lives in two places: `docker-compose.yml` (host port -> container port) and
  `protops_app/entrypoint.py::_serve` (the port uvicorn listens on inside the container).
- This file serves three things: `/api/health` (here), the catalog's `/api/...` routes (from
  `protops_catalog.api.router`) and the web UI at `/`, which is plain static files.
- The API is not part of running jobs: the CLI and the runners talk to the DB and storage directly.
  It shows whichever DB it was started with (`DATABASE_URL`).
- With `PROTOPS_API_KEY` set, the whole app wants that key (`protops_config.apikey`).
"""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from protops_config.config import MissingConfigError, StorageConfig
from protops_config.version import code_version
from protops_config.apikey import ApiKeys, protect, require_key_when_exposed
from protops_catalog.api import get_session_factory, router as catalog_router
from protops_db.schema_version import SCHEMA_HEADER, code_head
from protops_service.amnesty import grant_amnesty
from protops_service.limits import BodyLimitMiddleware
from protops_service.routers.runner import install_error_handlers, router as runner_router
from protops_service.routers.runs import router as runs_router, runners_router
from protops_service.routers.storage import router as storage_router
from protops_service.routers.structures import router as structures_router

# The web UI is index.html + app.js + style.css in `protops_app/static/` (no build step, no framework).
# It ships inside the image with the source, so a UI change needs the image rebuilt.
# `workloads.js` is its landing page; the data is `GET /api/v1/snapshot` (`protops_dashboard.query`).
UI_DIR = Path(__file__).parent / "static"
log = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """At start: runners that beat just before this API came up count as alive (`protops_service.amnesty`)."""
    try:
        grant_amnesty(get_session_factory())
    except Exception:   # the DB may not be up yet; the API still serves, and the runners' own beats resume
        log.exception("could not grant the restart amnesty")
    yield


app = FastAPI(title="protops", lifespan=lifespan)
app.include_router(catalog_router)  # every route of the catalog sits under /api (import, export, tables, SQL console)
app.include_router(storage_router)  # storage through the API for runners: /api/v1/storage
app.include_router(runners_router)
app.include_router(runs_router)    # users: mint a run token for a launcher: /api/v1/runs/{run}/runner-token
app.include_router(structures_router)   # users: a run's structure files by handle: /api/v1/structures
app.include_router(runner_router)   # the runner's routes: /api/v1/ping and /api/v1/runner/…
install_error_handlers(app)


@app.middleware("http")
async def stamp_schema(request, call_next):
    """Every answer says which database schema this API's code expects; `protops_cli.remote.Remote` compares it."""
    response = await call_next(request)
    response.headers[SCHEMA_HEADER] = code_head()
    return response


app.add_middleware(BodyLimitMiddleware)   # PROTOPS_MAX_BODY_MB on /api/v1/runner*


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/version")
def version() -> dict[str, str | None]:
    """Which code this API runs, which registry it hands out and where it keeps its data (`s3://bucket` or a folder):
    `protops whoami` / `login` show them. Behind the API key (unlike `/api/health`), so a 200 also says the key was accepted."""
    try:
        storage = StorageConfig.from_env().uri
    except MissingConfigError:   # an API without storage settings (a test, a half-set-up box) still answers
        storage = None
    return {"code": code_version(), "registry": os.environ.get("PROTOPS_REGISTRY") or None, "storage": storage}


# Last, so every /api route above wins over the static catch-all: Starlette tries routes in order, and a mount at "/"
# matches every path. `html=True` makes "/" answer with static/index.html. The page loads /app.js and /style.css from
# this same server and calls the API with relative URLs (`fetch("/api/...")`), so it works on whatever host and port
# serves it (localhost:8000, a tunnel, a lab box).
app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")

# PROTOPS_API_KEY set → every request needs it; unset → local-only, no auth.
# PROTOPS_EXPOSED=1 without a key won't start.
_keys = ApiKeys.from_env()
require_key_when_exposed("127.0.0.1", _keys, exposed=os.environ.get("PROTOPS_EXPOSED") == "1")
protect(app, _keys)
