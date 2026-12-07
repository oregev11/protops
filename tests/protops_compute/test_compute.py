"""Compute job contract with a fake provider and fake container client:
provisioning, health-wait, job proxy, teardown — no real worker."""

import pytest

from protops_compute import Compute, ComputeError, EndpointProvider, JobSpec
from protops_core import SequenceBatch, SequenceRecord
from protops_model_harness.contract import CONTRACT_VERSION, ResultsPage

ENDPOINT = "http://worker-1:8000"
SPEC = JobSpec(model_image="protops-model-mock-score:abc", task="score",
               batch=SequenceBatch(items=[SequenceRecord(item_id="a", sequence="MK")]))


class FakeProvider:
    def __init__(self, teardown_error: Exception | None = None):
        self.provisioned, self.torn_down = [], []
        self.teardown_error = teardown_error

    def provision(self, model_image):
        self.provisioned.append(model_image)
        return ENDPOINT

    def status(self, endpoint):
        return "running"

    def teardown(self, endpoint):
        self.torn_down.append(endpoint)
        if self.teardown_error:
            raise self.teardown_error


class FakeClient:
    def __init__(self, unhealthy_polls=0, metadata=None, run_error=None):
        self.base_url = ENDPOINT
        self.unhealthy_polls = unhealthy_polls
        self._metadata = metadata or {"name": "mock-score", "tasks": ["score"], "contract_version": CONTRACT_VERSION}
        self.run_error = run_error
        self.started, self.polled = [], []

    def is_healthy(self):
        if self.unhealthy_polls:
            self.unhealthy_polls -= 1
            return False
        return True

    def metadata(self):
        return self._metadata

    def start_run(self, task, batch):
        if self.run_error:
            raise self.run_error
        self.started.append((task, batch))

    def results(self, since):
        self.polled.append(since)
        return ResultsPage(items=[], next_cursor=since, done=True, produced_count=0, total_expected=None)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def make_compute(provider, client, timeout=10.0):
    clock = FakeClock()
    compute = Compute(provider, client_factory=lambda url: client, health_timeout_s=timeout,
                      health_interval_s=1.0, sleep=clock.sleep, clock=clock)
    return compute, clock


def test_submit_provisions_waits_for_health_then_starts_the_run():
    provider, client = FakeProvider(), FakeClient(unhealthy_polls=3)
    compute, clock = make_compute(provider, client)

    job_id = compute.submit(SPEC)

    assert job_id == ENDPOINT
    assert provider.provisioned == [SPEC.model_image]
    assert clock.now == 3.0  # waited through 3 unhealthy polls
    assert client.started == [(SPEC.task, SPEC.batch)]
    assert provider.torn_down == []


def test_start_returns_the_checked_metadata_and_sends_nothing():
    provider, client = FakeProvider(), FakeClient()
    compute, _ = make_compute(provider, client)

    started = compute.start(SPEC.model_image, "score")

    assert started.endpoint == ENDPOINT
    assert started.metadata["name"] == "mock-score"
    assert client.started == []  # the caller builds the batch from the metadata, then sends it
    assert provider.torn_down == []


def test_send_posts_the_batch_and_tears_down_when_it_fails():
    provider, client = FakeProvider(), FakeClient(run_error=RuntimeError("422"))
    compute, _ = make_compute(provider, client)

    with pytest.raises(RuntimeError, match="422"):
        compute.send(ENDPOINT, "score", SPEC.batch)

    assert provider.torn_down == [ENDPOINT]


def test_health_timeout_fails_and_tears_down():
    provider = FakeProvider()
    compute, _ = make_compute(provider, FakeClient(unhealthy_polls=100), timeout=5.0)

    with pytest.raises(ComputeError, match="not healthy after 5s"):
        compute.submit(SPEC)
    assert provider.torn_down == [ENDPOINT]


@pytest.mark.parametrize("metadata, match", [
    ({"tasks": ["score"], "contract_version": CONTRACT_VERSION + 1}, "contract"),
    ({"name": "mock-generate", "tasks": ["generate"], "contract_version": CONTRACT_VERSION},
     "doesn't do 'score'; its tasks: generate"),
])
def test_wrong_contract_or_task_fails_before_run_and_tears_down(metadata, match):
    provider, client = FakeProvider(), FakeClient(metadata=metadata)
    compute, _ = make_compute(provider, client)

    with pytest.raises(ComputeError, match=match):
        compute.submit(SPEC)
    assert client.started == []
    assert provider.torn_down == [ENDPOINT]


def test_failed_post_run_tears_down_and_reraises():
    provider = FakeProvider()
    compute, _ = make_compute(provider, FakeClient(run_error=RuntimeError("409")))

    with pytest.raises(RuntimeError, match="409"):
        compute.submit(SPEC)
    assert provider.torn_down == [ENDPOINT]


def test_teardown_is_best_effort():
    provider = FakeProvider(teardown_error=ConnectionError("worker already gone"))
    compute, _ = make_compute(provider, FakeClient())

    compute.teardown(ENDPOINT)  # doesn't raise
    assert provider.torn_down == [ENDPOINT]


def test_poll_results_and_status_proxy_to_the_container_and_provider():
    client = FakeClient()
    compute, _ = make_compute(FakeProvider(), client)

    assert compute.poll_results(ENDPOINT, "7").done is True
    assert client.polled == ["7"]
    assert compute.status(ENDPOINT) == "running"


def test_endpoint_provider_uses_the_given_container_and_never_stops_it():
    provider = EndpointProvider("http://localhost:8001/")
    assert provider.provision("ignored:tag") == "http://localhost:8001"
    provider.teardown("http://localhost:8001")  # no-op: we didn't start it
    assert provider.status("http://127.0.0.1:1") == "failed"  # nothing listens on port 1
