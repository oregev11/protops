"""A real HTTP server on a free port, in a thread, for tests that call the API from several threads.

`TestClient` is fine for one caller; runner tests are multi-threaded (a heartbeat thread beside the loop), so
the contract suite talks to a real uvicorn instead. `runner_app` is the runner's router on a fresh app, wired to
the test's session factory, storage and token settings.
"""

import threading
import time

import uvicorn
from fastapi import FastAPI

from protops_catalog.api import get_session, get_session_factory, get_storage_backend
from protops_service.limits import BodyLimitMiddleware
from protops_service.routers.runner import install_error_handlers, router
from protops_service.routers.storage import router as storage_router
from protops_service.tokens import get_auth_config


def runner_app(factory, storage, config) -> FastAPI:
    """`storage` may be a callable returning the storage to use *now*, for tests that swap it mid-test."""
    app = FastAPI()
    app.include_router(router)
    app.include_router(storage_router)
    install_error_handlers(app)

    def session():
        with factory() as open_session:
            yield open_session

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_storage_backend] = storage if callable(storage) else (lambda: storage)
    app.dependency_overrides[get_auth_config] = lambda: config
    app.add_middleware(BodyLimitMiddleware)
    return app


class LiveServer:
    def __init__(self, app: FastAPI, host: str = "127.0.0.1"):
        """`host="0.0.0.0"` when a container must reach it (a runner container goes through `host.docker.internal`)."""
        self.app, self.host, self.port = app, host, 0
        self._new()

    def _new(self) -> None:
        self.server = uvicorn.Server(uvicorn.Config(self.app, host=self.host, port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, name="live-api", daemon=True)

    def restart(self) -> "LiveServer":
        """Start it again on the same port, as an API restart looks to a client."""
        self._new()
        return self.start()

    def start(self) -> "LiveServer":
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("the test API did not start")
            time.sleep(0.01)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        return self

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)
