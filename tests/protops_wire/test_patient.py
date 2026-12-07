"""Waiting out a short outage of the server without failing a running shard."""

import pytest

from protops_storage.api import ApiStorageError, ApiStorageUnavailable
from protops_storage.backend import StorageObjectNotFoundError
from protops_storage.patient import PatientStorage
from protops_wire import PROTOCOL_VERSION, RunnerPort
from protops_wire.compat import check_compatible
from protops_wire.dto import ProtocolInfo
from protops_wire.errors import Forbidden, ProtocolMismatch, Unavailable
from protops_wire.patient import PatientPort, call_patiently


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


def patience(clock, **kwargs):
    return dict(sleep=clock.sleep, clock=clock, **kwargs)


def flaky(failures, result="ok", error=Unavailable):
    calls = []

    def call():
        calls.append(1)
        if len(calls) <= failures:
            raise error("down")
        return result

    return call, calls


def test_a_call_that_finds_the_server_down_is_repeated_with_growing_pauses_until_it_works():
    clock = Clock()
    call, calls = flaky(4)
    assert call_patiently(call, what="x", **patience(clock)) == "ok"
    assert len(calls) == 5 and clock.slept == [1.0, 2.0, 4.0, 8.0]


def test_the_pause_stops_growing_at_the_cap():
    clock = Clock()
    call, _ = flaky(8)
    call_patiently(call, what="x", **patience(clock, max_pause_s=5.0, max_wait_s=1000))
    assert clock.slept == [1.0, 2.0, 4.0, 5.0, 5.0, 5.0, 5.0, 5.0]


def test_it_gives_up_when_the_total_wait_would_pass_the_limit():
    clock = Clock()
    call, _ = flaky(100)
    with pytest.raises(Unavailable):
        call_patiently(call, what="x", **patience(clock, max_wait_s=10))
    assert sum(clock.slept) <= 10


def test_it_stops_waiting_when_the_runner_is_draining():
    clock = Clock()
    call, calls = flaky(100)
    with pytest.raises(Unavailable):
        call_patiently(call, what="x", **patience(clock, should_stop=lambda: len(calls) >= 3))
    assert len(calls) == 3


def test_a_refusal_is_not_waited_for():
    clock = Clock()
    call, calls = flaky(5, error=Forbidden)
    with pytest.raises(Forbidden):
        call_patiently(call, what="x", **patience(clock))
    assert len(calls) == 1 and clock.slept == []


class FakePort:
    def __init__(self):
        self.calls = {"claimable_count": 0, "heartbeat": 0}

    def claimable_count(self):
        self.calls["claimable_count"] += 1
        if self.calls["claimable_count"] < 3:
            raise Unavailable("down")
        return 7

    def heartbeat(self, *args, **kwargs):
        self.calls["heartbeat"] += 1
        raise Unavailable("down")


def test_the_port_wrapper_waits_for_every_call_except_the_heartbeat():
    clock, inner = Clock(), FakePort()
    port = PatientPort(inner, **patience(clock))
    assert port.claimable_count() == 7 and inner.calls["claimable_count"] == 3
    with pytest.raises(Unavailable):
        port.heartbeat()                     # its own loop tries again in a few seconds: no patience here
    assert inner.calls["heartbeat"] == 1


def test_the_wrapper_still_looks_like_a_runner_port():
    class All:
        def __getattr__(self, name):
            return lambda *a, **k: None
    assert isinstance(PatientPort(All()), RunnerPort)


class FakeStorage:
    def __init__(self, failures, error):
        self.failures, self.error, self.puts = failures, error, 0

    def put(self, key, data, content_type="x"):
        self.puts += 1
        if self.puts <= self.failures:
            raise self.error("down")
        return key

    def get(self, uri):
        raise StorageObjectNotFoundError(uri)

    def delete(self, uri):
        pass

    def url_for(self, uri):
        return "http://api/" + uri


def test_patient_storage_waits_for_an_unreachable_api_but_not_for_a_refusal_or_a_missing_object():
    clock = Clock()
    flaky_store = FakeStorage(2, ApiStorageUnavailable)
    assert PatientStorage(flaky_store, **patience(clock)).put("runs/RUN-1/log.txt", b"") == "runs/RUN-1/log.txt"
    assert flaky_store.puts == 3

    with pytest.raises(ApiStorageError) as refused:
        PatientStorage(FakeStorage(5, ApiStorageError), **patience(clock)).put("k", b"")
    assert not isinstance(refused.value, Unavailable)
    with pytest.raises(StorageObjectNotFoundError):
        PatientStorage(FakeStorage(0, ApiStorageError), **patience(clock)).get("k")
    assert PatientStorage(flaky_store).url_for("k") == "http://api/k"


def test_a_runner_and_server_with_overlapping_protocols_are_compatible():
    check_compatible(ProtocolInfo(protocol=PROTOCOL_VERSION, min_protocol=PROTOCOL_VERSION, server_version="r1"))
    check_compatible(ProtocolInfo(protocol=PROTOCOL_VERSION + 3, min_protocol=1, server_version="r2"))


def test_a_runner_newer_or_older_than_the_server_is_told_which_side_to_update():
    with pytest.raises(ProtocolMismatch, match="update the server"):
        check_compatible(ProtocolInfo(protocol=PROTOCOL_VERSION - 1, min_protocol=1, server_version="old"))
    with pytest.raises(ProtocolMismatch, match="newer runner image"):
        check_compatible(ProtocolInfo(protocol=PROTOCOL_VERSION + 5, min_protocol=PROTOCOL_VERSION + 2,
                                      server_version="new"))
