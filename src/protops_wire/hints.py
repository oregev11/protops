"""The two answers a CLI gets from an API that is not the one it expects, said the same way by every client.

    route_missing(404, "Not Found")   a route the API doesn't have: the API is older than this CLI
    key_hint(url, sent=True)          a 401/403: no key, or a key the API does not accept
"""

SHIP_IMAGE = "ship the current image (cloud: scripts/cloud/restart_api.sh aws --env protops_aws.env; local: docker compose up -d --build)"


def route_missing(status: int, detail: str) -> bool:
    """True for FastAPI's answer to a path or method it does not have (`{"detail": "Not Found"}` on a 404, `Method Not
    Allowed` on a 405), not for a 404 a route raises itself (`no run 'RUN-9'`).

    Example:
        >>> route_missing(404, "Not Found"), route_missing(404, "no run 'RUN-9'"), route_missing(405, "Method Not Allowed")
        (True, False, True)
    """
    return (status, detail) in ((404, "Not Found"), (405, "Method Not Allowed"))


def old_api_message(url: str, path: str) -> str:
    return f"the API at {url} has no {path}: it is older than this CLI. {SHIP_IMAGE[0].upper()}{SHIP_IMAGE[1:]}"


def key_hint(url: str, status: int, sent: bool) -> str:
    """What to do about a 401/403: set a key, or replace the one that was sent (a hub's key changes when it is re-applied)."""
    if sent:
        return (f"the API at {url} refused ({status}): the key in PROTOPS_API_KEY is not accepted by it. A hub's key changes "
                "when it is created again: load the current one (cloud: scripts/cloud/env.sh aws, then source protops_aws.env)")
    return f"the API at {url} refused ({status}): set PROTOPS_API_KEY to its key"
