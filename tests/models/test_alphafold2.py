"""alphafold2's task method with a fake model: no JAX, no weights, no Docker (models/README.md).
The real model is exercised by `scripts/smoke_model.sh alphafold2`."""

import json

import pytest

from alphafold2 import adapter as module
from alphafold2.adapter import Alphafold2Adapter, Fold
from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods


class FakeAlphafold2(Alphafold2Adapter):
    """Folds every sequence into a one-line "PDB" (None for sequences starting with Z) and records its calls."""

    def __init__(self):
        self.calls = []

    def load(self) -> None:
        pass

    def predict(self, sequences, model, num_recycles, seed):
        self.calls.append((list(sequences), model, num_recycles, seed))
        return [None if s.startswith("Z") else Fold(f"ATOM fold-of-{s}", 91.5, 0.8) for s in sequences]


def scores(record: SequenceRecord) -> dict[str, float]:
    return {s.metric: s.value for s in record.scores}


def test_the_adapter_declares_generate_only():
    assert list(task_methods(FakeAlphafold2())) == ["generate"]


def test_a_fold_keeps_the_input_item_id_so_no_second_sequence_is_created():
    [out] = FakeAlphafold2().generate([SequenceRecord("7", "MKTAYIAK")], {})

    assert out.item_id == "7" and out.parent_id is None and out.sequence is None  # the contract (module docstring)
    assert (out.structure, out.structure_format) == ("ATOM fold-of-MKTAYIAK", "pdb")
    assert scores(out) == {"alphafold2_plddt_mean": 91.5, "alphafold2_ptm": 0.8}


def test_params_reach_the_model_as_numbers_with_defaults():
    model = FakeAlphafold2()
    list(model.generate([SequenceRecord("1", "MK")], {}))
    list(model.generate([SequenceRecord("1", "MK")], {"model": "4", "num_recycles": 10, "seed": 5}))

    assert [c[1:] for c in model.calls] == [(1, 3, 0), (4, 10, 5)]


def test_a_network_outside_1_to_5_stops_the_run():
    with pytest.raises(ValueError, match="networks 1-5"):
        list(FakeAlphafold2().generate([SequenceRecord("1", "MK")], {"model": 6}))


def test_item_errors_keep_their_place_and_the_run_carries_on():
    out = list(FakeAlphafold2().generate([
        SequenceRecord("1", None, structure="ATOM …"), SequenceRecord("2", "ZZZ"), SequenceRecord("3", "MK")], {}))

    assert [o.item_id for o in out] == ["1", "2", "3"]
    assert (out[0].status, out[0].error) == ("error", "alphafold2 folds sequences; this item has none")
    assert out[1].status == "error" and "no structure" in out[1].error
    assert out[2].status == "ok" and out[2].structure == "ATOM fold-of-MK"


def test_sequences_are_folded_in_chunks(monkeypatch):
    monkeypatch.setattr(module, "CHUNK", 2)
    model = FakeAlphafold2()
    out = list(model.generate([SequenceRecord(str(i), "M" * (i + 1)) for i in range(5)], {}))

    assert [len(c[0]) for c in model.calls] == [2, 2, 1] and [o.item_id for o in out] == list("01234")


def test_read_takes_the_top_ranked_prediction_and_averages_its_plddt(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "s0_unrelaxed_rank_001_alphafold2_ptm_model_4_seed_000.pdb").write_text("ATOM top")
    (out / "s0_unrelaxed_rank_002_alphafold2_ptm_model_1_seed_000.pdb").write_text("ATOM second")
    (out / "s0_scores_rank_001_alphafold2_ptm_model_4_seed_000.json").write_text(json.dumps({"plddt": [90, 80, 70], "ptm": 0.7}))

    assert Alphafold2Adapter.read(str(tmp_path), "s0") == Fold("ATOM top", 80.0, 0.7)
    assert Alphafold2Adapter.read(str(tmp_path), "s1") is None


def test_a_colabfold_failure_carries_its_stderr(monkeypatch):
    import subprocess

    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "colabfold_batch", stderr="RESOURCE_EXHAUSTED: out of memory\n")

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(RuntimeError, match="exit 1.*RESOURCE_EXHAUSTED: out of memory"):
        Alphafold2Adapter().predict(["MKT"], model=1, num_recycles=1, seed=0)
