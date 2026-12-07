"""protops-wire: the contract between a runner on a GPU machine and the server.

Imports nothing that touches the database or a storage backend; that is the point (K8).
"""

from protops_wire.errors import (
    Conflict, Forbidden, NotFound, PortError, ProtocolMismatch, ServerNotConfigured, TooBusy, Unauthorized, Unavailable,
)
from protops_wire.port import RunnerPort

PROTOCOL_VERSION = 1       # bump on a breaking change of dto.py / port.py; sent as `X-Protops-Protocol`
MIN_PROTOCOL_VERSION = 1   # the oldest runner a server still serves

__all__ = [
    "Conflict", "Forbidden", "MIN_PROTOCOL_VERSION", "NotFound", "PROTOCOL_VERSION", "PortError",
    "ProtocolMismatch", "RunnerPort", "ServerNotConfigured", "TooBusy", "Unauthorized", "Unavailable",
]
