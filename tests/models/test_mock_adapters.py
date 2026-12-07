"""The mock model: score() / generate() directly, no HTTP or Docker (one model, two tasks)."""

import pytest

from mock_model.adapter import MockAdapter
from protops_core import SequenceRecord
from protops_model_harness import ModelAdapter
from protops_model_harness.adapter import task_methods

INPUTS = [
    SequenceRecord(item_id="a", sequence="MKTAYIAK"),
    SequenceRecord(item_id="b", sequence="GGGG"),
]


def test_one_adapter_declares_both_tasks():
    assert isinstance(MockAdapter(), ModelAdapter)
    assert sorted(task_methods(MockAdapter())) == ["generate", "score"]


def test_score_scores_every_input_by_id():
    out = list(MockAdapter().score(INPUTS, {}))

    assert [r.item_id for r in out] == ["a", "b"]
    scores = {s.metric: s.value for s in out[0].scores}
    assert scores == {"length": 8.0, "hydrophobic_fraction": 4 / 8}  # M, A, I, A
    assert {s.metric: s.value for s in out[1].scores}["hydrophobic_fraction"] == 0.0


def test_generate_yields_linked_point_mutants():
    out = list(MockAdapter().generate(INPUTS, {"num_per_input": 3}))

    assert len(out) == 6
    assert [r.parent_id for r in out] == ["a"] * 3 + ["b"] * 3
    assert all(r.item_id is None for r in out)
    for record in out:
        parent = next(i.sequence for i in INPUTS if i.item_id == record.parent_id)
        assert len(record.sequence) == len(parent)
        assert sum(x != y for x, y in zip(record.sequence, parent)) == 1


def test_generate_is_deterministic_per_seed():
    run = lambda seed: [r.sequence for r in MockAdapter().generate(INPUTS, {"seed": seed})]
    assert run(0) == run(0)
    assert run(0) != run(1)


def test_generate_reports_an_empty_input_as_an_item_error_not_a_crash():
    out = list(MockAdapter().generate([SequenceRecord(item_id="e", sequence=""), *INPUTS[:1]], {}))

    assert (out[0].status, out[0].error, out[0].parent_id) == ("error", "empty sequence", "e")
    assert [r.status for r in out[1:]] == ["ok", "ok"]  # the rest of the batch still runs


def test_defaults_come_from_the_header_constants():
    from mock_model import adapter as gen

    out = list(MockAdapter().generate(INPUTS[:1], {}))
    assert len(out) == gen.DEFAULT_NUM_PER_INPUT


@pytest.mark.parametrize("task", ["score", "generate"])
def test_fail_after_raises_mid_run_like_an_untested_model(task):
    items = [SequenceRecord(item_id=str(n), sequence="MKTAY") for n in range(3)]
    outputs = getattr(MockAdapter(), task)(items, {"fail_after": 2})

    assert next(outputs) and next(outputs)
    with pytest.raises(RuntimeError, match=r"mock model failure after 2 output\(s\)"):
        next(outputs)
