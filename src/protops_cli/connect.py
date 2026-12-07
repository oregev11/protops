"""`protops login` and `protops whoami`: connect a terminal to an API once, and check that it is connected.

    check_hub("https://hub.example.com", key)   # -> Hub(reachable=True, key_ok=True, code='625b82c…', registry='…ecr…')
    describe(hub, local_code)                    # -> the lines `whoami` prints
"""

from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Hub:
    """What one look at an API found: is it up, did it take the key, which code and registry it reports."""

    url: str
    reachable: bool = False
    key_ok: bool = False
    code: str | None = None       # None: the API does not know its commit (an image built without GIT_SHA)
    registry: str | None = None
    storage: str | None = None    # where the API keeps its data: s3://bucket or a folder (None: an older API)
    old: bool = False             # an API from before `/api/v1/version`
    problem: str = ""


def check_hub(url: str, key: str | None, http: httpx.Client | None = None) -> Hub:
    """Ask `/api/health` (is it up) and `/api/v1/version` (does it take the key, which code runs).

    Example:
        >>> check_hub("http://localhost:8000", None)
        Hub(url='http://localhost:8000', reachable=True, key_ok=True, code='e03a7c9…', registry=None, old=False, problem='')
    """
    url, http = url.rstrip("/"), http or httpx.Client(timeout=10.0)
    try:
        http.get(f"{url}/api/health").raise_for_status()
    except httpx.HTTPError as exc:
        return Hub(url, problem=f"can't reach {url}: {exc}")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        answer = http.get(f"{url}/api/v1/version", headers=headers)
    except httpx.HTTPError as exc:
        return Hub(url, reachable=True, problem=f"the API answered /api/health but not /api/v1/version: {exc}")
    if answer.status_code in (401, 403):
        return Hub(url, reachable=True, problem="the API wants a key and refused this one" if key else "the API wants a key (--key)")
    if answer.status_code == 404:   # an API from before this route: it answered, so the key (if any) is fine
        return Hub(url, reachable=True, key_ok=True, old=True)
    if not answer.is_success:
        return Hub(url, reachable=True, problem=f"the API answered {answer.status_code} to /api/v1/version")
    return Hub(url, reachable=True, key_ok=True, code=answer.json().get("code"), registry=answer.json().get("registry"),
               storage=answer.json().get("storage"))


def same_code(hub_code: str | None, local_code: str | None) -> bool:
    """Both are git commits (the local one may end in `-dirty`); equal when one starts with the other's first 12 characters."""
    return bool(hub_code and local_code) and hub_code[:12] == local_code[:12]


def describe(hub: Hub, local_code: str | None, source: str) -> list[str]:
    """The `whoami` lines for a hub that was looked at (`source`: where the API address came from).

    Example:
        >>> describe(Hub("https://hub", True, True, "625b82c3", "r.example/ecr"), "e03a7c98", "~/.config/protops/env")[0]
        'API:      https://hub   (from ~/.config/protops/env)'
    """
    lines = [f"API:      {hub.url}   (from {source})"]
    if not hub.reachable or not hub.key_ok:
        return lines + [f"status:   {hub.problem}"]
    lines.append("status:   reachable, key accepted")
    if hub.registry:
        lines.append(f"registry: {hub.registry}")
    if hub.storage:
        lines.append(f"storage:  {hub.storage}" + ("   (look inside: scripts/cloud/s3.sh ls)" if hub.storage.startswith("s3://") else ""))
    if hub.old:
        lines.append("code:     the API is older than this checkout (it cannot tell its version): ship the new code to it "
                     "(cloud: scripts/cloud/restart_api.sh aws --env protops_aws.env; lab box or laptop: docker compose up -d --build api)")
    elif hub.code is None:
        lines.append("code:     the API does not know its commit (its image was built without --build-arg GIT_SHA=…)")
    elif not same_code(hub.code, local_code):
        lines.append(f"code:     the API runs {hub.code[:12]}, this checkout is {(local_code or 'unknown')[:12]}: "
                     "if you expect them to match, ship it (cloud: scripts/cloud/restart_api.sh aws --env protops_aws.env; "
                     "lab box or laptop: docker compose up -d --build api)")
    else:
        lines.append(f"code:     the API runs this checkout ({hub.code[:12]})")
    return lines
