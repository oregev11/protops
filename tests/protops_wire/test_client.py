"""ApiClient: headers, retries with backoff, and the status -> exception mapping."""

import httpx
import pytest

from protops_wire import PROTOCOL_VERSION
from protops_wire.client import ApiClient
from protops_wire.dto import Beat, GpuStatusReq
from protops_wire.errors import Conflict, Forbidden, NotFound, PortError, ProtocolMismatch, Unauthorized, Unavailable

BEAT = {"status": "running", "lost": False}


def client(handler, **kwargs) -> tuple[ApiClient, list[httpx.Request], list[float]]:
    seen, slept = [], []

    def record(request):
        seen.append(request)
        return handler(request)

    api = ApiClient("http://api:8000/", "prt1.t.s", http=httpx.Client(transport=httpx.MockTransport(record)),
                    sleep=slept.append, jitter=lambda: 0.5, **kwargs)
    return api, seen, slept


def test_every_call_carries_the_token_and_the_protocol_version():
    api, seen, _ = client(lambda r: httpx.Response(200, json=BEAT))
    assert api.call("GET", "/x", None, Beat) == Beat(status="running", lost=False)
    assert seen[0].headers["authorization"] == "Bearer prt1.t.s"
    assert seen[0].headers["x-protops-protocol"] == str(PROTOCOL_VERSION)
    assert str(seen[0].url) == "http://api:8000/x"


def test_a_body_goes_as_json_and_a_204_needs_no_reply_model():
    api, seen, _ = client(lambda r: httpx.Response(204))
    assert api.call("POST", "/y", GpuStatusReq(host_id="00000000-0000-0000-0000-000000000001")) is None
    assert seen[0].read() == b'{"host_id":"00000000-0000-0000-0000-000000000001"}'


def test_a_replacement_token_is_used_from_then_on():
    api, seen, _ = client(lambda r: httpx.Response(200, json=BEAT))
    api.call("GET", "/a", None, Beat)
    api.set_token("prt1.new.tok")
    api.call("GET", "/b", None, Beat)
    assert [r.headers["authorization"] for r in seen] == ["Bearer prt1.t.s", "Bearer prt1.new.tok"]


@pytest.mark.parametrize("status, error", [(401, Unauthorized), (403, Forbidden), (404, NotFound), (409, Conflict),
                                           (426, ProtocolMismatch), (400, PortError), (422, PortError)])
def test_a_refusal_is_mapped_to_its_exception_with_the_servers_reason_and_not_retried(status, error):
    api, seen, slept = client(lambda r: httpx.Response(status, json={"detail": "because"}))
    with pytest.raises(error, match="because"):
        api.call("GET", "/x", None, Beat)
    assert len(seen) == 1 and slept == []


def test_a_busy_server_is_retried_with_growing_jittered_waits_then_succeeds():
    answers = [httpx.Response(503), httpx.Response(502), httpx.Response(504), httpx.Response(200, json=BEAT)]
    api, seen, slept = client(lambda r: answers.pop(0), backoff_s=1.0)
    assert api.call("GET", "/x", None, Beat).status == "running"
    assert len(seen) == 4 and slept == [1.0, 2.0, 4.0]   # 1 s * 2^n * (0.5 + 0.5)


def test_a_server_that_stays_busy_is_unavailable_after_the_last_try():
    api, seen, slept = client(lambda r: httpx.Response(503), retries=3)
    with pytest.raises(Unavailable, match="503"):
        api.call("GET", "/x", None, Beat)
    assert len(seen) == 3 and len(slept) == 2   # no wait after the last try


def test_a_connection_that_fails_is_retried_like_a_busy_server():
    calls = []

    def flaky(request):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json=BEAT)

    api, _, _ = client(flaky)
    assert api.call("GET", "/x", None, Beat).status == "running" and len(calls) == 3


def test_a_server_bug_is_an_error_not_a_retry_loop():
    api, seen, _ = client(lambda r: httpx.Response(500, json={"detail": "boom"}))
    with pytest.raises(PortError, match="500: boom") as raised:
        api.call("GET", "/x", None, Beat)
    assert not isinstance(raised.value, Unavailable) and len(seen) == 1
