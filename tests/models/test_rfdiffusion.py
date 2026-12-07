"""rfdiffusion's task method with a fake model: no GPU, no weights, no Docker (models/README.md).
The real model is exercised by `scripts/smoke_model.sh rfdiffusion` on a GPU host."""

import pytest

from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods
from rfdiffusion.adapter import INPUT_PDB, RfdiffusionAdapter, build_overrides, check_mode, residue_count

PDB = "".join(f"ATOM  {i:5d}  CA  GLY {c}{i:4d}      0.000   0.000   0.000  1.00  0.00           C\n"
              for c, n in (("A", 3), ("B", 2)) for i in range(1, n + 1))  # chain A: 3 residues, chain B: 2


class FakeRfdiffusion(RfdiffusionAdapter):
    """Writes `num_designs` tiny backbones and records the calls; `empty` makes it produce nothing."""

    def __init__(self, empty=False):
        self.calls, self.empty = [], empty

    def load(self) -> None:
        pass

    def run_inference(self, overrides, pdb, num_designs):
        self.calls.append((overrides, pdb, num_designs))
        return [] if self.empty else [PDB] * num_designs


def test_the_adapter_declares_generate_only():
    assert list(task_methods(FakeRfdiffusion())) == ["generate"]


def test_unconditional_uses_the_sequence_length_and_links_designs_to_the_item():
    fake = FakeRfdiffusion()
    outs = list(fake.generate([SequenceRecord("7", "G" * 100)], {"num_samples": 2}))

    assert fake.calls[0][0][-1] == "contigmap.contigs=[100-100]" and fake.calls[0][2] == 2
    assert [(o.item_id, o.parent_id, o.structure_format) for o in outs] == [(None, "7", "pdb")] * 2
    assert outs[0].sequence == "G" * 5 and outs[0].structure == PDB   # poly-Gly, one per CA


def test_unconditional_contigs_param_overrides_the_length():
    [o] = FakeRfdiffusion().generate([SequenceRecord("1", "G")], {"contigs": "80-120"})
    assert o.parent_id == "1"
    assert build_overrides("unconditional", SequenceRecord("1", "G"), {"contigs": "80-120"})[-1] == "contigmap.contigs=[80-120]"


def test_partial_diffusion_is_the_default_for_a_structure_and_covers_every_chain():
    item = SequenceRecord("3", structure=PDB)
    assert check_mode({}, item) == "partial_diffusion"
    assert build_overrides("partial_diffusion", item, {"partial_T": 10}) == [
        "diffuser.T=50", f"inference.input_pdb={INPUT_PDB}", "contigmap.contigs=[A1-3/B1-2]", "diffuser.partial_T=10"]


def test_motif_scaffolding_needs_contigs():
    item = SequenceRecord("3", structure=PDB)
    assert build_overrides("motif_scaffolding", item, {"contigs": "10-40/A1-3/10-40"})[-1] == "contigmap.contigs=[10-40/A1-3/10-40]"
    [out] = FakeRfdiffusion().generate([item], {"mode": "motif_scaffolding"})
    assert out.status == "error" and "contigs" in out.error


def test_binder_needs_hotspots_and_uses_the_complex_checkpoint():
    item = SequenceRecord("3", structure=PDB)
    overrides = build_overrides("binder", item, {"contigs": "A1-3/0 70-100", "hotspot_res": "A1, A2"})
    assert "ppi.hotspot_res=[A1,A2]" in overrides and any(o.endswith("Complex_base_ckpt.pt") for o in overrides)
    [out] = FakeRfdiffusion().generate([item], {"mode": "binder", "contigs": "A1-3/0 70-100"})
    assert out.status == "error" and "hotspot_res" in out.error


def test_a_bad_item_is_an_item_error_and_the_run_carries_on():
    outs = list(FakeRfdiffusion().generate([SequenceRecord("1", ""), SequenceRecord("2", "G" * 9)], {}))
    assert (outs[0].item_id, outs[0].status) == ("1", "error") and outs[1].parent_id == "2"


def test_a_structure_mode_on_a_sequence_item_is_an_item_error():
    [out] = FakeRfdiffusion().generate([SequenceRecord("1", "G" * 9)], {"mode": "partial_diffusion"})
    assert out.status == "error" and "structure" in out.error


def test_no_design_produced_is_an_item_error():
    [out] = FakeRfdiffusion(empty=True).generate([SequenceRecord("1", "G" * 9)], {})
    assert out.status == "error" and "no design" in out.error


@pytest.mark.parametrize("mode", ["symmetric", "fold_conditioned"])
def test_future_modes_raise_instead_of_running(mode):
    with pytest.raises(NotImplementedError, match="future version"):
        list(FakeRfdiffusion().generate([SequenceRecord("1", "G" * 9)], {"mode": mode}))


def test_an_unknown_mode_or_num_samples_breaks_the_run():
    with pytest.raises(ValueError, match="mode"):
        list(FakeRfdiffusion().generate([SequenceRecord("1", "G")], {"mode": "magic"}))
    with pytest.raises(ValueError, match="num_samples"):
        list(FakeRfdiffusion().generate([SequenceRecord("1", "G")], {"num_samples": 0}))


def test_residue_count_counts_ca_atoms():
    assert residue_count(PDB) == 5


def test_the_model_script_runs_without_pythonpath(monkeypatch):
    """This wrapper is also called `rfdiffusion` and sits on PYTHONPATH in the image: the child would import it
    instead of upstream's package (RUN-59: No module named 'rfdiffusion.util')."""
    import subprocess

    seen = {}
    monkeypatch.setenv("PYTHONPATH", "/app")

    def fake_run(command, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert RfdiffusionAdapter().run_inference(["diffuser.T=1"], None, 1) == []
    assert "PYTHONPATH" not in seen["env"] and "PATH" in seen["env"]


def test_unconditional_points_input_pdb_at_the_repo_copy_because_the_default_path_is_missing_in_the_image():
    overrides = build_overrides("unconditional", SequenceRecord("1", "G" * 100), {})

    assert any(o.startswith("inference.input_pdb=") and o.endswith("/examples/input_pdbs/1qys.pdb") for o in overrides)
    assert overrides[-1] == "contigmap.contigs=[100-100]"
