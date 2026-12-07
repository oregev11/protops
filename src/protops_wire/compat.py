"""Do this runner and that server speak the same protocol?

Both know their `PROTOCOL_VERSION`; the server also says the oldest runner it still serves (`min_protocol`).
A runner asks `GET /api/v1/ping` once at start and refuses to run against a server it does not understand,
with a message that says which side to update, instead of failing later in some call.
"""

from protops_wire import PROTOCOL_VERSION
from protops_wire.dto import ProtocolInfo
from protops_wire.errors import ProtocolMismatch


def check_compatible(server: ProtocolInfo) -> None:
    """Raise `ProtocolMismatch` unless this runner's protocol is one the server serves.

    Example:
        >>> check_compatible(ProtocolInfo(protocol=1, min_protocol=1, server_version="abc"))   # fine
    """
    if PROTOCOL_VERSION > server.protocol:
        raise ProtocolMismatch(f"this runner speaks protocol {PROTOCOL_VERSION} but the server (release "
                               f"{server.server_version}) only speaks up to {server.protocol}: update the server, "
                               "or run an older runner image")
    if PROTOCOL_VERSION < server.min_protocol:
        raise ProtocolMismatch(f"this runner speaks protocol {PROTOCOL_VERSION} but the server (release "
                               f"{server.server_version}) needs at least {server.min_protocol}: use a newer runner image")
