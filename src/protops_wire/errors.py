"""What can go wrong between a runner and the server, as one small family of exceptions.

A *lost claim* is not one of these: it is a normal answer (`Beat.lost`, `PageAck.status == "lost"`),
because the runner handles it as control flow, not as a failure.
"""


class PortError(RuntimeError):
    """Base of everything a `RunnerPort` raises."""


class NotFound(PortError):
    """The run, shard or runner is not there (HTTP 404)."""


class Conflict(PortError):
    """The call does not fit the current state, e.g. `start_inputs` on a shard that is not `queued` (HTTP 409)."""


class Unauthorized(PortError):
    """The token is missing, malformed, expired or signed for another server (HTTP 401). Not a lost claim:
    the runner retries a few times, logs loudly and exits with its own reason."""


class Forbidden(PortError):
    """The token is valid but not for this run, shard or storage key (HTTP 403)."""


class TooBusy(PortError):
    """The server is already doing as many of this kind of work as it allows (HTTP 429 + `Retry-After`): ask again later.
    `retry_after_s` is how long the client should wait."""

    def __init__(self, message: str, retry_after_s: int = 30):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class Unavailable(PortError):
    """The server could not be reached or answered 5xx after the client's retries. Transient by nature:
    heartbeats keep trying, a page is re-sent (it is idempotent)."""


class ProtocolMismatch(PortError):
    """The runner and the server speak protocol versions that do not overlap (HTTP 426)."""


class ServerNotConfigured(PortError):
    """The server cannot do this because a setting is missing (no run-token secret, no runner address, a launcher
    that failed). A 503 that a client must not retry in a loop: the message says what to set."""

