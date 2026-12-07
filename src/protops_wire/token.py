"""One run token, shared by every client a runner uses.

A runner talks to the server through two clients, the port and the storage. The server hands over a fresh token
in a heartbeat reply once the old one is half used up; both clients must switch together, so they read the
token from one box instead of keeping a copy each.
"""

from dataclasses import dataclass


@dataclass
class TokenBox:
    value: str
