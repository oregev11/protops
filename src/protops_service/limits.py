"""A cap on request bodies for the runner's routes.

A result page carries structure files, so a runner's POST can be large; this keeps a runaway one from filling the
API's memory. `PROTOPS_MAX_BODY_MB` (default 64) applies to `/api/v1/runner*`; the storage routes have their own
per-object cap (`PROTOPS_MAX_OBJECT_MB`). Over the cap is a 413: by `Content-Length` when the client sends one,
else counted on the stream.
"""

import os

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_MAX_BODY_MB = 64


def max_body_bytes() -> int:
    return int(float(os.environ.get("PROTOPS_MAX_BODY_MB", DEFAULT_MAX_BODY_MB)) * 1024 * 1024)


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, prefix: str = "/api/v1/runner"):
        self.app, self.prefix = app, prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix):
            await self.app(scope, receive, send)
            return
        limit = max_body_bytes()
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and int(declared) > limit:
            await self._too_big(scope, receive, send, limit)
            return
        seen = 0

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                raise _TooBig
            return message

        try:
            await self.app(scope, counted, send)
        except _TooBig:
            await self._too_big(scope, receive, send, limit)

    @staticmethod
    async def _too_big(scope: Scope, receive: Receive, send: Send, limit: int) -> None:
        response = JSONResponse({"detail": f"a request body may be at most {limit // (1024 * 1024)} MiB"},
                                status_code=413)
        await response(scope, receive, send)


class _TooBig(Exception):
    pass
