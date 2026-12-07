"""ESM-IF adapter: the task methods driven directly, with a fake model in
place of the three model calls, so no torch, weights or container are needed. The real
model is exercised by `scripts/smoke_model.sh esm_if` and the opt-in integration test.
"""

import math

import pytest

from esm_if.adapter import EsmIfAdapter, ItemError, parse_positions
from protops_core import SequenceRecord

BACKBONE_LENGTH = 5


class FakeEsmIf(EsmIfAdapter):
    """Every structure has one 5-residue chain "A" with native sequence MKTAY."""

    def __init__(self):
        self.samples = 0
        self.seeded = None

    def load(self) -> None:
        pass

    def backbone(self, pdb_text, chain):
        if chain not in (None, "A"):
            raise ItemError(f"chain {chain} not in the structure (it has A)")
        return "coords", "MKTAY"

    numbers = [10, 11, 12, 13, 14]  # the structure numbers its residues 10..14

    def residue_numbers(self, pdb_text, chain):
        return self.numbers

    def sample(self, coords, temperature, partial_seq=None):
        self.samples += 1
        self.partial = partial_seq
        return "GSGSG"

    def log_likelihood(self, coords, sequence):
        return -1.5

    def seed(self, seed):
        self.seeded = seed


def structure(item_id="1"):
    return SequenceRecord(item_id=item_id, structure="ATOM …")


def test_the_adapter_declares_generate_and_score():
    from protops_model_harness.adapter import task_methods

    assert sorted(task_methods(FakeEsmIf())) == ["generate", "score"]


def test_generate_yields_num_samples_per_structure_linked_to_its_item():
    out = list(FakeEsmIf().generate([structure("1"), structure("2")], {"num_samples": 3}))

    assert [r.parent_id for r in out] == ["1"] * 3 + ["2"] * 3
    assert all(r.item_id is None and r.sequence == "GSGSG" and r.status == "ok" for r in out)


def test_generate_seeds_only_when_asked():
    adapter = FakeEsmIf()
    list(adapter.generate([structure()], {}))
    assert adapter.seeded is None
    list(adapter.generate([structure()], {"seed": 7}))
    assert adapter.seeded == 7


def test_generate_reports_a_bad_item_and_carries_on():
    out = list(FakeEsmIf().generate([SequenceRecord(item_id="1", sequence="MKTAY"), structure("2")], {}))

    assert out[0].status == "error" and "needs a structure" in out[0].error and out[0].parent_id == "1"
    assert out[1].parent_id == "2" and out[1].status == "ok"


def test_a_chain_the_structure_does_not_have_is_an_item_error():
    [out] = FakeEsmIf().generate([structure()], {"chain": "B"})
    assert out.status == "error" and "chain B not in the structure (it has A)" in out.error


def test_score_gives_log_likelihood_and_perplexity_for_each_pair():
    [scored] = FakeEsmIf().score([SequenceRecord(item_id="1", sequence="GSGSG", structure="ATOM …")], {})

    assert scored.item_id == "1" and [s.metric for s in scored.scores] == ["esm_if_ll", "esm_if_perplexity"]
    assert scored.scores[0].value == -1.5 and scored.scores[1].value == pytest.approx(math.exp(1.5))


@pytest.mark.parametrize("item, error", [
    (SequenceRecord(item_id="1", sequence="GSG", structure="ATOM …"), "the sequence has 3 residues, the backbone 5"),
    (SequenceRecord(item_id="1", structure="ATOM …"), "needs a sequence and a structure"),
    (SequenceRecord(item_id="1", sequence="GSGSG"), "needs a structure"),
])
def test_score_reports_an_item_it_cannot_score(item, error):
    [out] = FakeEsmIf().score([item], {})
    assert out.status == "error" and error in out.error and out.item_id == "1"


def test_generate_designs_the_whole_chain_unless_asked_for_a_region():
    adapter = FakeEsmIf()
    list(adapter.generate([structure()], {}))
    assert adapter.partial is None


def test_design_positions_mask_only_those_residues_and_keep_the_native_rest():
    adapter = FakeEsmIf()
    list(adapter.generate([structure()], {"design_positions": "10,12-13"}))
    assert adapter.partial == ["<mask>", "K", "<mask>", "<mask>", "Y"]


def test_a_single_position_arrives_as_a_number():
    adapter = FakeEsmIf()
    list(adapter.generate([structure()], {"design_positions": 12}))
    assert adapter.partial == ["M", "K", "<mask>", "A", "Y"]


def test_a_position_outside_the_chain_is_an_item_error_naming_the_range():
    [out] = FakeEsmIf().generate([structure()], {"design_positions": "12,99"})
    assert out.status == "error" and "[99]" in out.error and "10..14" in out.error


@pytest.mark.parametrize("value, expected", [
    (None, set()), ("", set()), (121, {121}), ("121, 186", {121, 186}), ("3-5,9", {3, 4, 5, 9}),
])
def test_parse_positions(value, expected):
    assert parse_positions(value) == expected


@pytest.mark.parametrize("value", ["abc", "5-3", "1,,x"])
def test_parse_positions_rejects_what_it_cannot_read(value):
    with pytest.raises(ValueError, match="design_positions"):
        parse_positions(value)


@pytest.mark.parametrize("numbers", [[10, 11, 12], [10, 11, 11, 12, 13]])
def test_residue_numbers_that_do_not_map_one_to_one_are_an_item_error(numbers):
    adapter = FakeEsmIf()
    adapter.numbers = numbers
    [out] = adapter.generate([structure()], {"design_positions": "10"})
    assert out.status == "error" and "cannot map" in out.error


def test_a_gpu_model_uses_the_device_aware_calls_and_a_cpu_one_the_stock_ones(monkeypatch):
    """fair-esm's own sample/score_sequence build CPU tensors, so on a GPU the adapter must use its own versions."""
    import esm_if.adapter as module

    class Model:
        def sample(self, coords, partial_seq=None, temperature=1.0):
            return "stock"

    seen = []
    monkeypatch.setattr(module, "sample_on_device", lambda *args: seen.append(args) or "on-device")
    adapter = EsmIfAdapter()
    adapter.model = Model()

    assert adapter.sample("coords", 0.5) == "stock" and seen == []   # a test that skips load() is on the CPU
    adapter.device = "cuda"
    assert adapter.sample("coords", 0.5, ["M"]) == "on-device"
    assert seen == [(adapter.model, "coords", ["M"], 0.5, "cuda")]
