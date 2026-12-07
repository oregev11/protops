"""ModelClient against the real harness app — a contract test between the
platform and container sides of the HTTP contract."""

import httpx
import pytest
from fastapi.testclient import TestClient

from mock_model.adapter import MockAdapter
from protops_compute import ModelClient, ModelEndpointError
from protops_core import ScoreValue, SequenceBatch, SequenceRecord
from protops_model_harness import ModelInfo, create_app, task

MOCK_INFO = ModelInfo(name="mock-model", version="0.2.0")


def client_for(app) -> ModelClient:
    return ModelClient("http://model", http=TestClient(app))


def test_full_round_trip_parses_back_into_core_types():
    client = client_for(create_app(MockAdapter(), MOCK_INFO))
    assert client.is_healthy()
    assert client.metadata()["tasks"] == ["generate", "score"]  # one model, two tasks

    client.start_run("generate", SequenceBatch(items=[SequenceRecord(item_id="a", sequence="MKTAYIAK")], params={}))
    items, cursor = [], "0"
    while True:
        page = client.results(cursor)
        items += page.items
        cursor = page.next_cursor
        if page.done:
            break

    assert len(items) == 2 and page.total_expected is None
    assert all(isinstance(r, SequenceRecord) and r.parent_id == "a" for r in items)


def test_scores_parse_into_score_values():
    class Scorer:
        def load(self): ...

        @task("score")
        def score(self, items, params):
            yield SequenceRecord(item_id="a", scores=[ScoreValue("x", 1.5)])

    client = client_for(create_app(Scorer(), ModelInfo(name="s", version="1")))
    client.start_run("score", SequenceBatch(items=[SequenceRecord(item_id="a", sequence="M")]))
    page = client.results("0")
    while not page.items:
        page = client.results("0")
    assert page.items[0].scores == [ScoreValue("x", 1.5)]


def test_error_status_raises():
    client = client_for(create_app(MockAdapter(), MOCK_INFO))
    with pytest.raises(ModelEndpointError, match="409"):
        client.results("0")  # before /run


def test_unreachable_container():
    def refuse(request):
        raise httpx.ConnectError("connection refused")

    client = ModelClient("http://gone", http=httpx.Client(transport=httpx.MockTransport(refuse)))
    assert client.is_healthy() is False
    with pytest.raises(ModelEndpointError, match="connection refused"):
        client.metadata()


def test_a_crashed_model_task_is_its_own_error_with_the_models_message():
    """The harness's 500 "model run failed: …" becomes ModelRunFailedError: not worth retrying."""
    from protops_compute import ModelRunFailedError

    client = client_for(create_app(MockAdapter(), MOCK_INFO))
    client.start_run("score", SequenceBatch(items=[SequenceRecord(item_id=str(n), sequence="MKT") for n in range(3)],
                                            params={"fail_after": 1}))
    cursor = "0"
    with pytest.raises(ModelRunFailedError) as failure:
        for _ in range(200):   # page out what it produced, then hit the failure
            cursor = client.results(cursor).next_cursor
    assert failure.value.model_error == "RuntimeError: mock model failure after 1 output(s) (--param fail_after=1)"
