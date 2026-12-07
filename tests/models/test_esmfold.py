"""esmfold's task method with a fake model: no weights, no Docker (models/README.md). The real model is
exercised by `scripts/smoke_model.sh esmfold`."""

import pytest

from esmfold.adapter import EsmfoldAdapter, Fold
from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods


class FakeEsmfold(EsmfoldAdapter):
    """Folds every sequence into a one-line "PDB" and records how it was called."""

    def __init__(self):
        self.calls = []

    def load(self) -> None:
        pass

    def fold(self, sequence, num_recycles, chunk_size):
        self.calls.append((sequence, num_recycles, chunk_size))
        if sequence.startswith("OOM"):
            raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
        if sequence.startswith("BROKEN"):
            raise RuntimeError("cuDNN error")
        return Fold(pdb=f"ATOM fold-of-{sequence}", plddt_mean=88.5, ptm=0.91)


def scores(record: SequenceRecord) -> dict[str, float]:
    return {s.metric: s.value for s in record.scores}


def test_the_adapter_declares_generate_only():
    assert list(task_methods(FakeEsmfold())) == ["generate"]


def test_a_fold_keeps_the_input_item_id_so_no_second_sequence_is_created():
    [out] = FakeEsmfold().generate([SequenceRecord("7", "MKTAYIAK")], {})

    assert out.item_id == "7" and out.parent_id is None and out.sequence is None  # the contract (module docstring)
    assert (out.structure, out.structure_format) == ("ATOM fold-of-MKTAYIAK", "pdb")
    assert scores(out) == {"esmfold_plddt_mean": 88.5, "esmfold_ptm": 0.91}


def test_params_reach_the_model_as_numbers_and_default_to_the_models_own():
    model = FakeEsmfold()
    list(model.generate([SequenceRecord("1", "MK")], {}))
    list(model.generate([SequenceRecord("2", "MK")], {"num_recycles": "2", "chunk_size": 64}))

    assert model.calls == [("MK", None, None), ("MK", 2, 64)]


def test_an_item_without_a_sequence_is_an_item_error_and_the_run_carries_on():
    out = list(FakeEsmfold().generate([SequenceRecord("1", None, structure="ATOM …"), SequenceRecord("2", "MK")], {}))

    assert (out[0].status, out[0].error) == ("error", "esmfold folds sequences; this item has none")
    assert out[1].status == "ok" and out[1].structure


def test_running_out_of_memory_is_an_item_error_but_any_other_failure_stops_the_run():
    out = list(FakeEsmfold().generate([SequenceRecord("1", "OOMLONG"), SequenceRecord("2", "MK")], {}))
    assert out[0].status == "error" and "out of memory folding 7 residues" in out[0].error and "chunk_size=64" in out[0].error
    assert out[1].status == "ok"

    with pytest.raises(RuntimeError, match="cuDNN"):
        list(FakeEsmfold().generate([SequenceRecord("1", "BROKEN")], {}))
