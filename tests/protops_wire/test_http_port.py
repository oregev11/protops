"""HttpRunnerPort has exactly the shape of RunnerPort, every call over HTTP."""

import inspect

import httpx

from protops_wire import RunnerPort
from protops_wire.client import ApiClient
from protops_wire.http_port import HttpRunnerPort


def port(reply=None) -> HttpRunnerPort:
    return HttpRunnerPort(ApiClient("http://api", "prt1.t.s", http=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=reply or {"count": 3})))))


def test_it_is_a_runner_port_with_every_signature_matching():
    assert isinstance(port(), RunnerPort)
    for name, method in inspect.getmembers(RunnerPort, inspect.isfunction):
        if not name.startswith("_"):
            assert list(inspect.signature(getattr(HttpRunnerPort, name)).parameters) == \
                list(inspect.signature(method).parameters), name


def test_a_simple_call_goes_to_its_route_and_parses_the_reply():
    assert port().claimable_count() == 3
