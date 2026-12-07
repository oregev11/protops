"""ESM-2 adapter: the score method driven directly, with a fake model in place of
the one model call, so no torch, transformers or weights are needed. The real model is
exercised by `scripts/smoke_model.sh esm2`.
"""

import math

import pytest

from esm2.adapter import AMINO_ACIDS, Esm2Adapter, mutation_effect
from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods


class FakeEsm2(Esm2Adapter):
    """A masked model that likes G (-0.1) and dislikes everything else (-2), except W (-4); it counts its passes."""

    def load(self) -> None:
        pass

    def residue_log_probs(self, sequence):
        self.regular_passes = getattr(self, "regular_passes", 0) + 1   # one pass, whatever the length
        return [-3.0 if residue == "W" else -1.0 for residue in sequence]

    def masked_log_probs(self, sequence):
        self.passes = getattr(self, "passes", 0) + len(sequence)   # one forward pass per position
        row = [-0.1 if a == "G" else -4.0 if a == "W" else -2.0 for a in AMINO_ACIDS]
        return [row] * len(sequence)


def scores(record: SequenceRecord) -> dict[str, float]:
    return {s.metric: s.value for s in record.scores}


def test_the_adapter_declares_score_only():
    assert list(task_methods(FakeEsm2())) == ["score"]


def test_regular_is_the_default_one_unmasked_pass_and_keeps_the_old_metric_names():
    adapter = FakeEsm2()
    [out] = adapter.score([SequenceRecord("1", "MKWA")], {})

    assert out.item_id == "1" and out.status == "ok"
    assert scores(out)["esm2_ll"] == pytest.approx(-1.5)  # (-1 -1 -3 -1) / 4
    assert scores(out)["esm2_perplexity"] == pytest.approx(math.exp(1.5))
    assert adapter.regular_passes == 1 and not hasattr(adapter, "passes")


def test_masked_mode_is_the_mean_masked_log_likelihood_with_its_own_metric_names():
    adapter = FakeEsm2()
    [out] = adapter.score([SequenceRecord("1", "GGWA")], {"mode": "masked"})

    assert list(scores(out)) == ["esm2_pll", "esm2_pll_perplexity"]
    assert scores(out)["esm2_pll"] == pytest.approx((-0.1 - 0.1 - 4.0 - 2.0) / 4)
    assert scores(out)["esm2_pll_perplexity"] == pytest.approx(math.exp(1.55))
    assert adapter.passes == 4 and not hasattr(adapter, "regular_passes")   # one pass per position


@pytest.mark.parametrize("params, message", [
    ({"mode": "fancy"}, "mode must be one of regular, masked, got 'fancy'"),
    ({"mode": "regular", "wildtype": "GG"}, "wildtype needs mode=masked"),
])
def test_a_bad_mode_is_an_item_error_for_every_item(params, message):
    out = list(FakeEsm2().score([SequenceRecord("a", "GG"), SequenceRecord("b", "GA")], params))
    assert [(o.status, o.error) for o in out] == [("error", message)] * 2


def test_wildtype_mode_scores_the_substitutions_against_one_set_of_passes():
    adapter = FakeEsm2()
    out = list(adapter.score(
        [SequenceRecord("a", "GAWG"), SequenceRecord("b", "GGGG"), SequenceRecord("c", "GGWG")], {"wildtype": "GGWG"}))

    # a: G->G none, G->A (-2 - -0.1), W->W none, G->G none
    assert scores(out[0])["esm2_mm"] == pytest.approx(-1.9)
    assert scores(out[1])["esm2_mm"] == pytest.approx(3.9)   # W->G: -0.1 - -4.0
    assert scores(out[2])["esm2_mm"] == 0.0           # the wild type scores 0 against itself
    assert adapter.passes == 4                          # the wild type's 4 positions once, for all 3 items


def test_wildtype_mode_reports_only_esm2_mm():
    [out] = FakeEsm2().score([SequenceRecord("a", "GA")], {"wildtype": "GG"})
    assert list(scores(out)) == ["esm2_mm"]


def test_a_wildtype_of_another_length_is_an_item_error_and_the_run_carries_on():
    out = list(FakeEsm2().score([SequenceRecord("a", "GAG"), SequenceRecord("b", "GA")], {"wildtype": "GG"}))

    assert (out[0].status, out[0].error) == ("error", "sequence has 3 residues, wildtype has 2")
    assert out[1].status == "ok"


def test_a_wildtype_with_odd_letters_is_an_item_error():
    [out] = FakeEsm2().score([SequenceRecord("a", "GG")], {"wildtype": "GX"})
    assert out.status == "error" and "outside the 20 amino acids: X" in out.error


def test_wildtype_is_case_and_whitespace_insensitive():
    [out] = FakeEsm2().score([SequenceRecord("a", "GA")], {"wildtype": " gg "})
    assert out.status == "ok"


def test_an_item_without_a_sequence_is_an_item_error_and_the_run_carries_on():
    out = list(FakeEsm2().score([SequenceRecord("1", None, structure="ATOM …"), SequenceRecord("2", "GG")], {}))

    assert (out[0].status, out[0].error) == ("error", "esm2 scores sequences; this item has none")
    assert out[1].status == "ok" and scores(out[1])["esm2_ll"] == pytest.approx(-1.0)


def test_mutation_effect_is_log_p_mutant_minus_log_p_wildtype_summed_over_substitutions():
    row = [-1.0] * 20
    row[AMINO_ACIDS.index("A")] = -0.5
    assert mutation_effect([row, row], "GG", "AA") == pytest.approx(1.0)


def test_the_adapter_loads_the_revision_the_dockerfile_bakes_in():
    """`snapshot_download(revision=<hash>)` writes no `main` ref, so an offline `from_pretrained` must ask for the hash too."""
    from pathlib import Path

    from esm2.adapter import REVISION, SOURCE

    dockerfile = (Path(__file__).parents[2] / "models" / "esm2" / "Dockerfile").read_text()
    assert f"snapshot_download('{SOURCE}', revision='{REVISION}'" in dockerfile
