"""check_api: refuse to start on a machine that cannot use the API, saying what to fix."""

import pytest

from protops_runner.runner import RunnerSetupError, check_api
from protops_wire import PROTOCOL_VERSION
from protops_wire.dto import ProtocolInfo
from protops_wire.errors import Forbidden, ProtocolMismatch, Unauthorized, Unavailable

OK = ProtocolInfo(protocol=PROTOCOL_VERSION, min_protocol=1, server_version="r1")
ENV = {"RUNNER_HOST": "lab-1", "PROTOPS_API_URL": "http://api:8000"}


class FakePort:
    def __init__(self, ping=OK, run="the run"):
        self._ping, self._run = ping, run

    def ping(self):
        if isinstance(self._ping, Exception):
            raise self._ping
        return self._ping

    def get_run(self):
        if isinstance(self._run, Exception):
            raise self._run
        return self._run


def test_a_reachable_compatible_server_with_a_valid_token_returns_the_run():
    assert check_api(FakePort(), ENV) == "the run"


def test_an_unreachable_api_names_the_machine_the_url_and_what_to_check():
    with pytest.raises(RunnerSetupError, match=r"lab-1 can't reach the API \(http://api:8000\).*PROTOPS_API_URL"):
        check_api(FakePort(ping=Unavailable("connection refused\nmore")), ENV)


def test_a_server_the_runner_does_not_understand_says_which_side_to_update():
    with pytest.raises(RunnerSetupError, match="update the server"):
        check_api(FakePort(ping=ProtocolInfo(protocol=PROTOCOL_VERSION - 1, min_protocol=1, server_version="old")), ENV)


def test_a_refused_token_says_it_may_have_expired():
    with pytest.raises(RunnerSetupError, match="refused this runner's token.*expired"):
        check_api(FakePort(run=Unauthorized("bad signature")), ENV)


def test_any_other_refusal_is_reported_with_the_url():
    with pytest.raises(RunnerSetupError, match=r"can't use the API \(http://api:8000\): .*another run"):
        check_api(FakePort(run=Forbidden("this token is for another run")), ENV)
    with pytest.raises(RunnerSetupError, match="protocol"):
        check_api(FakePort(run=ProtocolMismatch("different protocol")), ENV)
