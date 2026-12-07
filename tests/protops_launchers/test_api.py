"""Asking the API for a run token."""

import httpx
import pytest

from protops_launchers import LauncherError
from protops_launchers.api import mint_runner_token


def http(handler) -> tuple[httpx.Client, list[httpx.Request]]:
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(record)), seen


def test_the_token_is_asked_for_by_run_and_the_users_key_is_sent_when_there_is_one():
    client, seen = http(lambda r: httpx.Response(200, json={"token": "prt1.a.b"}))
    assert mint_runner_token({"PROTOPS_API_URL": "http://api:8000/", "PROTOPS_API_KEY": "k3y"}, "RUN-7", client) == "prt1.a.b"
    assert seen[0].method == "POST" and str(seen[0].url) == "http://api:8000/api/v1/runs/RUN-7/runner-token"
    assert seen[0].headers["authorization"] == "Bearer k3y"


def test_without_a_key_none_is_sent():
    client, seen = http(lambda r: httpx.Response(200, json={"token": "t"}))
    mint_runner_token({"PROTOPS_API_URL": "http://api:8000"}, "RUN-7", client)
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize("status, text", [(503, "no PROTOPS_TOKEN_SECRET"), (401, "PROTOPS_API_KEY"), (403, "PROTOPS_API_KEY"),
                                          (404, "404")])
def test_each_refusal_says_what_to_fix(status, text):
    client, _ = http(lambda r: httpx.Response(status, text="no such run"))
    with pytest.raises(LauncherError, match=text):
        mint_runner_token({"PROTOPS_API_URL": "http://api:8000"}, "RUN-7", client)


def test_an_unreachable_api_is_a_clear_error():
    def down(request):
        raise httpx.ConnectError("refused")

    client, _ = http(down)
    with pytest.raises(LauncherError, match="can't reach the API at http://api:8000 to get a token for RUN-7"):
        mint_runner_token({"PROTOPS_API_URL": "http://api:8000"}, "RUN-7", client)


# ---- start_runner_via_api ---------------------------------------------------------------

from protops_launchers.api import start_runner_via_api  # noqa: E402

ENV = {"PROTOPS_API_URL": "http://api:8000", "PROTOPS_API_KEY": "k3y", "PROTOPS_USER": "alice"}


def api_server(launches, start_timeout_s=None):
    """A fake API: POST /start answers `started`, then each GET /launch pops the next status; DELETE /launch stops it."""
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(202, json={"launch_ref": "protops-runner-RUN-7-a", "launcher": "local",
                                             "start_timeout_s": start_timeout_s})
        if request.method == "DELETE":
            return httpx.Response(200, json={"text": "stopped"})
        return httpx.Response(200, json=launches.pop(0))

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_the_runner_is_started_by_the_api_and_found_once_it_registers():
    client, seen = api_server([{"alive": True, "runners": [], "logs": ["boot"]},
                               {"alive": True, "runners": [{"hid": "RNR-5", "status": "running"}], "logs": []}])
    polls = []
    assert start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], sleep=polls.append, http=client) == \
        ("RNR-5", "local", "protops-runner-RUN-7-a")
    post = seen[0]
    assert post.url.path == "/api/v1/runs/RUN-7/start" and post.headers["authorization"] == "Bearer k3y"
    assert post.read() == b'{"runner_args":["--run","RUN-7"],"started_by":"alice"}' and polls == [1.0]
    assert seen[1].url.params["launch_ref"] == "protops-runner-RUN-7-a"


def test_a_runner_that_exits_first_shows_its_last_lines():
    client, _ = api_server([{"alive": False, "runners": [], "logs": ["boot", "RUN-7 needs A100 GPUs"]}])
    with pytest.raises(LauncherError, match="exited before registering; its last lines:\n  boot\n  RUN-7 needs A100"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], sleep=lambda s: None, http=client)


def test_a_start_that_never_registers_is_stopped_so_no_machine_keeps_billing():
    client, seen = api_server([{"alive": True, "runners": [], "logs": []}] * 5)
    ticks = iter(range(0, 1000, 30))
    with pytest.raises(LauncherError, match="didn't register"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], sleep=lambda s: None, clock=lambda: next(ticks), http=client)

    deleted = [r for r in seen if r.method == "DELETE"]
    assert len(deleted) == 1 and deleted[0].url.params["launch_ref"] == "protops-runner-RUN-7-a"


def test_a_cloud_start_waits_as_long_as_the_api_says():
    client, _ = api_server([{"alive": True, "runners": [], "logs": []}] * 3 +
                           [{"alive": True, "runners": [{"hid": "RNR-5", "status": "running"}], "logs": []}],
                           start_timeout_s=1800.0)
    ticks = iter(range(0, 10000, 100))   # 300 s pass: past the default 60 s, within 1800 s
    assert start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], sleep=lambda s: None, clock=lambda: next(ticks),
                                http=client)[0] == "RNR-5"


def test_a_runner_that_never_registers_times_out_with_its_lines():
    client, _ = api_server([{"alive": True, "runners": [], "logs": ["still booting"]}] * 5)
    ticks = iter(range(0, 1000, 30))
    with pytest.raises(LauncherError, match="didn't register within 60s \\(stopped\\); its last lines:\n  still booting"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], sleep=lambda s: None, clock=lambda: next(ticks), http=client)


@pytest.mark.parametrize("status, text", [(401, "PROTOPS_API_KEY"), (503, "PROTOPS_RUNNER_API_URL"), (409, "not the runner's flags")])
def test_the_apis_refusals_reach_the_user_with_their_reason(status, text):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, json={"detail": text})))
    with pytest.raises(LauncherError, match=text if status != 401 else "refused"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], http=client)


def test_a_start_on_an_older_api_and_a_rejected_key_say_so():
    old = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404, json={"detail": "Not Found"})))
    with pytest.raises(LauncherError, match="has no /api/v1/runs/RUN-7/start: it is older than this CLI"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], http=old)
    refused = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"detail": "x"})))
    with pytest.raises(LauncherError, match="key in PROTOPS_API_KEY is not accepted"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], http=refused)
    with pytest.raises(LauncherError, match="set PROTOPS_API_KEY to its key"):
        start_runner_via_api({"PROTOPS_API_URL": "http://api:8000"}, "RUN-7", ["--run", "RUN-7"], http=refused)


def test_an_unreachable_api_is_a_clear_error_here_too():
    def down(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(LauncherError, match="can't reach the API at http://api:8000 to start a runner for RUN-7"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], http=httpx.Client(transport=httpx.MockTransport(down)))



def test_the_start_request_may_wait_for_a_cloud_launch_but_the_polls_stay_short():
    """SkyPilot's first start creates the jobs controller VM (minutes); a 60 s read gave up on a start the API finished."""
    client, seen = api_server([{"alive": True, "runners": [{"hid": "RNR-5", "status": "running"}], "logs": []}])
    start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], http=client)
    assert seen[0].extensions["timeout"]["read"] == 1800.0
    assert seen[1].extensions["timeout"]["read"] <= 60.0   # the client's own, not the long one


def test_a_slow_start_reports_progress_until_it_returns_and_then_stops(monkeypatch):
    import threading
    import time

    lines = []
    client, _ = api_server([{"alive": True, "runners": [{"hid": "RNR-5", "status": "idle"}], "logs": []}])
    slow = client._transport.handler

    def late(request):
        time.sleep(0.12) if request.method == "POST" else None   # the blocking POST /start of a cloud launch
        return slow(request)

    client = httpx.Client(transport=httpx.MockTransport(late))
    got = start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], http=client, progress=lines.append, tick_s=0.02)

    assert got[0] == "RNR-5"
    assert len(lines) >= 2 and "RUN-7: starting the runner" in lines[0] and "protops run cancel RUN-7" in lines[0]
    settled = len(lines)
    time.sleep(0.1)
    assert len(lines) == settled and not [t for t in threading.enumerate() if "_tick" in str(t._target)]   # no ticker left behind


def test_the_ticker_stops_when_the_start_is_refused():
    import time

    lines = []
    refused = httpx.Client(transport=httpx.MockTransport(lambda r: (time.sleep(0.06), httpx.Response(409, json={"detail": "no"}))[1]))
    with pytest.raises(LauncherError):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], http=refused, progress=lines.append, tick_s=0.02)
    settled = len(lines)
    time.sleep(0.1)
    assert settled >= 1 and len(lines) == settled


def test_a_spot_start_says_it_may_be_waiting_for_capacity_not_booting():
    """The 'a cloud VM takes 4-6 minutes' line is wrong while SkyPilot retries for spot capacity."""
    import threading

    from protops_launchers.api import _tick

    lines, done = [], threading.Event()
    ticks = iter([False, True])
    done.wait = lambda every: next(ticks)   # one tick, then stop

    _tick(done, 0, lines.append, "RUN-7", lambda: 125.0, 0.0, spot=True)

    assert len(lines) == 1 and "waiting for spot capacity or booting, 2m05s" in lines[0] and "4-6 minutes" not in lines[0]
    assert "protops run cancel RUN-7" in lines[0]


def busy_then_ok(busy_answers, retry_after="30"):
    """POST /start answers 429 `busy_answers` times, then 202; GET /launch finds the runner at once."""
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "POST":
            if len(seen) <= busy_answers:
                return httpx.Response(429, json={"detail": "3 runner start(s) already in progress"}, headers={"Retry-After": retry_after})
            return httpx.Response(202, json={"launch_ref": "protops-runner-RUN-7-a", "launcher": "skypilot", "start_timeout_s": None})
        return httpx.Response(200, json={"alive": True, "runners": [{"hid": "RNR-5", "status": "running"}], "logs": []})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_a_busy_hub_is_waited_out_as_retry_after_says_and_the_user_is_told():
    client, seen = busy_then_ok(2, retry_after="45")
    pauses, lines = [], []
    assert start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], sleep=pauses.append, http=client, progress=lines.append,
                                tick_s=1000) == ("RNR-5", "skypilot", "protops-runner-RUN-7-a")
    assert pauses[:2] == [45.0, 45.0] and sum(r.method == "POST" for r in seen) == 3
    assert len(lines) == 2 and "waiting 45s for a free slot" in lines[0]


def test_a_hub_that_stays_busy_ends_in_a_clear_error_and_starts_nothing():
    client, seen = busy_then_ok(99)
    ticks = iter(range(0, 100000, 100))
    with pytest.raises(LauncherError, match="stayed busy for 15 min .*PROTOPS_MAX_CONCURRENT_STARTS"):
        start_runner_via_api(ENV, "RUN-7", ["--run", "RUN-7"], sleep=lambda s: None, clock=lambda: next(ticks), http=client)
    assert all(r.method == "POST" for r in seen)   # nothing was started, so nothing needs stopping
