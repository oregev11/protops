"""The 4-endpoint contract via TestClient + a mock adapter — no real model,
no container."""

import pytest
from fastapi.testclient import TestClient

from protops_model_harness import CONTRACT_VERSION, DEFAULT_PREP, ModelInfo, create_app, task

from .mock_adapter import ScoreAndGenerateAdapter, ScoreLengthAdapter, wait_until

SCORE_INFO = ModelInfo(name="mock-score", version="0.1.0")


def client_for(adapter=None, info=SCORE_INFO) -> TestClient:
    return TestClient(create_app(adapter or ScoreLengthAdapter(), info))


def batch(n: int, task: str = "score") -> dict:
    return {
        "task": task,
        "items": [{"item_id": f"s{i}", "sequence": "M" * (i + 1)} for i in range(n)],
        "params": {},
    }


def poll_until_done(client) -> list[dict]:
    """Page through /results the way the orchestrator does; return all items."""
    items, cursor = [], "0"
    while True:
        page = client.get("/results", params={"since": cursor}).json()
        items += page["items"]
        cursor = page["next_cursor"]
        if page["done"]:
            return items


def test_health():
    assert client_for().get("/health").status_code == 200


def test_metadata_adds_contract_version_the_adapter_never_sets():
    body = client_for().get("/metadata").json()
    assert body == {
        "name": "mock-score",
        "version": "0.1.0",
        "tasks": ["score"],
        "prep": [dict(entry) for entry in DEFAULT_PREP],  # no recipe declared: the default
        "contract_version": CONTRACT_VERSION,
    }


def test_run_then_results_returns_every_scored_item():
    client = client_for()
    assert client.post("/run", json=batch(3)).status_code == 202

    items = poll_until_done(client)

    assert [i["item_id"] for i in items] == ["s0", "s1", "s2"]
    assert items[2]["scores"] == [{"metric": "length", "value": 3.0}]
    assert items[0]["status"] == "ok"


def test_results_reports_run_level_counts():
    client = client_for()
    client.post("/run", json=batch(3))
    poll_until_done(client)

    page = client.get("/results", params={"since": "3"}).json()
    assert page == {
        "items": [],
        "next_cursor": "3",
        "done": True,
        "produced_count": 3,
        "total_expected": 3,
    }


def test_generate_task_has_open_ended_total_expected():
    client = client_for(ScoreAndGenerateAdapter())
    client.post("/run", json=batch(2, task="generate"))
    poll_until_done(client)
    assert client.get("/results", params={"since": "2"}).json()["total_expected"] is None


def test_results_not_done_mid_run():
    adapter = ScoreLengthAdapter(hold_after=1)
    client = client_for(adapter)
    client.post("/run", json=batch(3))
    try:
        wait_until(lambda: client.get("/results").json()["produced_count"] == 1)
        assert client.get("/results").json()["done"] is False
    finally:
        adapter.gate.set()
    assert len(poll_until_done(client)) == 3


def test_second_run_is_refused_with_a_hint():
    client = client_for()
    client.post("/run", json=batch(1))
    response = client.post("/run", json=batch(1))
    assert response.status_code == 409
    assert "fresh container" in response.json()["detail"]


def test_results_before_run_is_refused():
    assert client_for().get("/results").status_code == 409


@pytest.mark.parametrize("cursor", ["abc", "-1", "99"])
def test_bad_cursor_is_400(cursor):
    client = client_for()
    client.post("/run", json=batch(1))
    poll_until_done(client)
    assert client.get("/results", params={"since": cursor}).status_code == 400


def test_run_rejects_malformed_batch():
    assert client_for().post("/run", json={"task": "score", "items": [{"sequence": "MK"}]}).status_code == 422


def test_adapter_failure_serves_produced_items_then_500():
    adapter = ScoreLengthAdapter(fail_after=2)
    client = client_for(adapter)
    client.post("/run", json=batch(5))
    assert adapter.stopped.wait(timeout=5)

    last_items = client.get("/results", params={"since": "0"}).json()
    assert [i["item_id"] for i in last_items["items"]] == ["s0", "s1"]
    assert last_items["done"] is False  # a failed run never reports done

    cursor = last_items["next_cursor"]
    wait_until(lambda: client.get("/results", params={"since": cursor}).status_code == 500)
    failed = client.get("/results", params={"since": cursor})
    assert "RuntimeError: boom" in failed.json()["detail"]


def test_polling_acknowledges_and_frees_earlier_items():
    client = client_for()
    client.post("/run", json=batch(3))
    poll_until_done(client)
    assert client.get("/results", params={"since": "3"}).status_code == 200

    # retrying the same cursor is fine (orchestrator crashed before persisting)
    assert client.get("/results", params={"since": "3"}).status_code == 200
    # but anything before it has been handed over and freed
    assert client.get("/results", params={"since": "0"}).status_code == 400


def test_rejects_object_that_is_not_an_adapter():
    class NoLoad:
        @task("score")
        def score(self, items, params): ...

    with pytest.raises(TypeError, match="ModelAdapter"):
        create_app(NoLoad(), SCORE_INFO)


def test_one_adapter_serves_every_task_it_declares_from_one_load():
    adapter = ScoreAndGenerateAdapter()
    adapter.load()
    client = client_for(adapter)
    assert client.get("/metadata").json()["tasks"] == ["generate", "score"]

    client.post("/run", json=batch(2, task="generate"))
    generated = poll_until_done(client)

    assert [(i["parent_id"], i["sequence"]) for i in generated] == [("s0", "MK"), ("s1", "MMK")]
    assert adapter.loads == 1


@pytest.mark.parametrize("task_name", ["generate", "fold"])  # registered but not declared / not registered
def test_a_task_the_model_does_not_declare_is_422(task_name):
    response = client_for().post("/run", json=batch(1, task=task_name))
    assert response.status_code == 422 and "its tasks: score" in response.json()["detail"]


def test_an_adapter_without_task_methods_is_rejected():
    class LoadOnly:
        def load(self): pass

    with pytest.raises(TypeError, match="declares no @task methods"):
        create_app(LoadOnly(), SCORE_INFO)


def test_an_unregistered_task_name_fails_when_the_adapter_is_defined():
    with pytest.raises(ValueError, match="unknown task 'fold'"):
        class Folder:
            def load(self): pass

            @task("fold")
            def fold(self, items, params): ...


def test_metadata_serves_the_models_own_recipe():
    info = ModelInfo(name="m", version="1", prep=[{"step": "drop_water"}, {"step": "strip_gaps"}])
    assert client_for(info=info).get("/metadata").json()["prep"] == [{"step": "drop_water"}, {"step": "strip_gaps"}]


def test_a_recipe_entry_without_a_step_name_fails_when_the_model_starts():
    with pytest.raises(ValueError, match="prep entry 2 needs a 'step' name"):
        ModelInfo(name="m", version="1", prep=[{"step": "strip_gaps"}, {"chains": "A"}])
