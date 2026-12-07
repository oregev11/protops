"""Ask the API for a run token: what a launcher does before it starts a runner.

    PROTOPS_API_URL=http://localhost:8000  [PROTOPS_API_KEY=…]   # where the API is, and the user's key if it has one

The token is for one run and nothing else; the machine the runner starts on gets it as `PROTOPS_API_TOKEN` and
no database or storage setting. The API must run with `PROTOPS_TOKEN_SECRET`, or it answers 503.
"""

import threading
import time
from collections.abc import Callable

import httpx

from protops_launchers.base import LauncherError
from protops_wire.hints import key_hint, old_api_message, route_missing


def mint_runner_token(env: dict, run_hid: str, http: httpx.Client | None = None) -> str:
    """A fresh run token for `run_hid` from the API at `env["PROTOPS_API_URL"]`, as the user (`PROTOPS_API_KEY`).

    Example:
        >>> mint_runner_token({"PROTOPS_API_URL": "http://localhost:8000"}, "RUN-7")[:5]
        'prt1.'
    """
    url, key = env["PROTOPS_API_URL"].rstrip("/"), env.get("PROTOPS_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        response = (http or httpx.Client(timeout=15.0)).post(f"{url}/api/v1/runs/{run_hid}/runner-token", headers=headers)
    except httpx.TransportError as exc:
        raise LauncherError(f"can't reach the API at {url} to get a token for {run_hid}: {exc}") from None
    if response.status_code == 503:
        raise LauncherError(f"the API at {url} has no PROTOPS_TOKEN_SECRET, so it cannot make run tokens: set it there")
    if response.status_code in (401, 403):
        raise LauncherError(key_hint(url, response.status_code, bool(key)))
    if not response.is_success:
        raise LauncherError(f"the API at {url} answered {response.status_code} for {run_hid}: {response.text[:200]}")
    return response.json()["token"]


# `POST …/start` answers when the launcher has started the runner. On a cloud launcher that is minutes the first time (SkyPilot
# creates its jobs controller VM first), so its read may wait this long; a client that gives up at 60 s abandons a start the API
# goes on to finish, and leaves a VM nobody tracks.
START_READ_TIMEOUT_S = 1800.0
# The API starts only so many runners at once and answers 429 + Retry-After to the rest: the CLI waits its turn this long.
BUSY_WAIT_S = 900.0


def start_runner_via_api(env: dict, run_hid: str, runner_args: list[str], *, wait_s: float = 60.0,
                         sleep=time.sleep, clock=time.monotonic, http: httpx.Client | None = None,
                         progress: Callable[[str], None] | None = None, tick_s: float = 20.0,
                         busy_wait_s: float = BUSY_WAIT_S) -> tuple[str, str, str]:
    """Ask the API to start a runner for `run_hid` (it picks the launcher: a setting of the API, not a flag here),
    then poll until the runner registers. Returns `(RNR-n, launcher, launch_ref)` like `start_runner`; raises
    `LauncherError` with the runner's last lines if it exits first or does not show up within `wait_s`. A busy API (429) is
    waited out for up to `busy_wait_s`, as `Retry-After` says. While it waits,
    `progress(line)` is called every `tick_s` seconds (the CLI prints it to stderr): a cloud start is silent for minutes.

    Example:
        >>> start_runner_via_api({"PROTOPS_API_URL": "http://localhost:8000"}, "RUN-7", ["--run", "RUN-7"])
        ('RNR-5', 'local', 'protops-runner-RUN-7-3f2a9c')
    """
    done = threading.Event()
    spot = "--spot" in runner_args
    ticker = threading.Thread(target=_tick, args=(done, tick_s, progress, run_hid, clock, clock(), spot), daemon=True) if progress else None
    if ticker:
        ticker.start()
    try:
        return _start_and_wait(env, run_hid, runner_args, wait_s, sleep, clock, http, progress, busy_wait_s)
    finally:
        done.set()   # the ticker stops on success, refusal or Ctrl-C alike, and no line comes after we return
        if ticker:
            ticker.join(timeout=2.0)


def _tick(done: threading.Event, every: float, progress: Callable[[str], None], run_hid: str, clock, begun: float,
          spot: bool = False) -> None:
    while not done.wait(every):
        elapsed = int(clock() - begun)
        if spot:   # after the first minutes, "booting" is mostly "no spot capacity yet"
            progress(f"{run_hid}: waiting for spot capacity or booting, {elapsed // 60}m{elapsed % 60:02d}s so far (no GPU is rented "
                     f"while it waits; with --spot-wait the API gives up at the deadline; Ctrl-C leaves it waiting: "
                     f"protops run cancel {run_hid} stops it)")
            continue
        progress(f"{run_hid}: starting the runner, {elapsed // 60}m{elapsed % 60:02d}s so far (a cloud VM takes 4-6 minutes the first "
                 f"time; Ctrl-C leaves the job running: protops run cancel {run_hid} stops it)")


def _post_start(client: httpx.Client, url: str, headers: dict, env: dict, run_hid: str, runner_args: list[str],
                sleep, clock, progress, busy_wait_s: float) -> httpx.Response:
    """POST the start; while the API answers 429 (too many starts in flight) wait `Retry-After` and ask again, up to `busy_wait_s`."""
    give_up = clock() + busy_wait_s
    while True:
        response = client.post(f"{url}/api/v1/runs/{run_hid}/start", headers=headers,
                               json={"runner_args": runner_args, "started_by": env.get("PROTOPS_USER")},
                               timeout=httpx.Timeout(60.0, read=START_READ_TIMEOUT_S))
        if response.status_code != 429:
            return response
        pause = float(response.headers.get("Retry-After") or 30)
        if clock() + pause > give_up:
            raise LauncherError(f"the API at {url} stayed busy for {busy_wait_s / 60:.0f} min (too many runner starts at once, "
                                f"PROTOPS_MAX_CONCURRENT_STARTS): try again later or start fewer at a time")
        if progress:
            progress(f"{run_hid}: the hub is already starting its limit of runners, waiting {pause:.0f}s for a free slot")
        sleep(pause)


def _start_and_wait(env: dict, run_hid: str, runner_args: list[str], wait_s: float, sleep, clock,
                    http: httpx.Client | None, progress=None, busy_wait_s: float = BUSY_WAIT_S) -> tuple[str, str, str]:
    url, key = env["PROTOPS_API_URL"].rstrip("/"), env.get("PROTOPS_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    client = http or httpx.Client(timeout=60.0)
    started, last = None, None
    try:
        started = _checked(_post_start(client, url, headers, env, run_hid, runner_args, sleep, clock, progress, busy_wait_s),
                           url, run_hid, bool(key))
        wait_s = max(wait_s, started.get("start_timeout_s") or 0)   # a cloud VM takes minutes to come up
        deadline = clock() + wait_s
        while clock() < deadline:
            last = _checked(client.get(f"{url}/api/v1/runs/{run_hid}/launch", headers=headers,
                                       params={"launch_ref": started["launch_ref"]}), url, run_hid, bool(key))
            if last["runners"]:
                return last["runners"][0]["hid"], started["launcher"], started["launch_ref"]
            if not last["alive"]:
                raise LauncherError(f"runner {started['launch_ref']} exited before registering; its last lines:\n"
                                    f"{_lines(last['logs'])}")
            sleep(1.0)
    except httpx.TransportError as exc:
        raise LauncherError(f"can't reach the API at {url} to start a runner for {run_hid}: {exc}") from None
    except LauncherError:
        _stop_unregistered(client, url, headers, run_hid, started)
        raise
    _stop_unregistered(client, url, headers, run_hid, started)
    raise LauncherError(f"runner {started['launch_ref']} didn't register within {wait_s:.0f}s (stopped); its last lines:\n"
                        f"{_lines((last or {}).get('logs', []))}")


def _stop_unregistered(client: httpx.Client, url: str, headers: dict, run_hid: str, started: dict | None) -> None:
    """Best effort: a start that never registered must not leave machines running (and billing)."""
    if started:
        try:
            client.delete(f"{url}/api/v1/runs/{run_hid}/launch", headers=headers, params={"launch_ref": started["launch_ref"]})
        except httpx.HTTPError:
            pass


def _lines(lines: list[str]) -> str:
    return "\n".join(f"  {line}" for line in lines) or "  (no output)"


def _checked(response: httpx.Response, url: str, run_hid: str, key_sent: bool = False) -> dict:
    if response.status_code in (401, 403):
        raise LauncherError(key_hint(url, response.status_code, key_sent))
    if not response.is_success:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        if route_missing(response.status_code, detail):
            raise LauncherError(old_api_message(url, response.request.url.path))
        raise LauncherError(f"the API at {url} couldn't start a runner for {run_hid} ({response.status_code}): {detail}")
    return response.json()
