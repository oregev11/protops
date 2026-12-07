"""proteina's task method and job building with a fake sampler: no weights, no GPU, no Docker (models/README.md).
The real model is exercised by `scripts/smoke_model.sh proteina` and examples/proteina on a GPU host."""

import pytest

from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods
from proteina.adapter import (CHECKPOINTS, ItemError, ProteinaAdapter, Sample, build_job, cath_prefix, check_contigs, check_mode,
                              motif_pieces, motif_rmsd, residue_count)


def backbone(points, chain="A", first=1):
    """A PDB with one CA per (x, y, z) point."""
    return "".join(f"ATOM  {i:5d}  CA  ALA {chain}{first + i:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00           C\n"
                   for i, (x, y, z) in enumerate(points))


PDB = backbone([(0, 0, 0), (3.8, 0, 0), (7.6, 0, 0)])   # 3 residues
MOTIF = backbone([(0, 0, 0), (3.8, 0, 0), (3.8, 3.8, 0), (7.6, 3.8, 1)], first=13)   # residues A13-A16


class FakeSampler:
    """Records the jobs and returns `nsamples` tiny backbones; `fail` raises that error instead; `contig` is the realized contig."""

    def __init__(self, fail=None, contig=None, vocabulary=None):
        self.jobs, self.fail, self.contig, self.cath_vocabulary = [], fail, contig, vocabulary or {}

    def sample(self, job):
        self.jobs.append(job)
        if self.fail:
            raise self.fail
        return [Sample(PDB, self.contig) for _ in range(job.nsamples)]


def adapter(**kwargs):
    fake = ProteinaAdapter()
    fake.sampler = FakeSampler(**kwargs)
    return fake


def seq(length=100):
    return SequenceRecord("1", "G" * length)


def test_the_adapter_declares_generate_only():
    assert list(task_methods(ProteinaAdapter())) == ["generate"]


def test_unconditional_is_the_default_for_a_sequence_and_uses_only_its_length():
    fake = adapter()
    outs = list(fake.generate([SequenceRecord("7", "G" * 100)], {"num_samples": 2, "seed": 1, "sampling": "ode", "noise_scale": 0.3}))

    [job] = fake.sampler.jobs
    assert (job.mode, job.nres, job.nsamples, job.seed, job.max_batch) == ("unconditional", 100, 2, 1, 5)
    assert (job.ckpt, job.sampling_mode, job.noise_scale, job.cath_code) == (CHECKPOINTS["200m"], "vf", 0.3, None)
    assert [(o.item_id, o.parent_id, o.structure_format) for o in outs] == [(None, "7", "pdb")] * 2
    assert outs[0].sequence == "AAA" and outs[0].structure == PDB and outs[0].scores == []   # poly-Ala, one per CA


def test_the_60m_model_is_a_param_of_unconditional_only():
    assert build_job("unconditional", seq(), {"model": "60m"}).ckpt == CHECKPOINTS["60m"]
    with pytest.raises(ValueError, match="200m or 60m"):
        build_job("unconditional", seq(), {"model": "400m"})
    assert build_job("fold_class", seq(), {"cath_code": "1.x.x.x", "model": "60m"}).ckpt == CHECKPOINTS["200m"]


@pytest.mark.parametrize("length, ok", [(49, False), (50, True), (256, True), (257, False), (0, False)])
def test_the_design_length_must_be_in_the_range_the_model_was_trained_on(length, ok):
    if ok:
        assert build_job("unconditional", seq(length), {}).nres == length
    else:
        with pytest.raises(ItemError, match="50-256"):
            build_job("unconditional", seq(length), {})


def test_fold_class_carries_the_code_and_the_guidance_weight():
    job = build_job("fold_class", seq(120), {"cath_code": " 3.40.x.x ", "guidance_weight": 2})
    assert (job.mode, job.nres, job.cath_code, job.guidance_weight, job.sampling_mode) == ("fold_class", 120, "3.40.x.x", 2.0, "sc")


def test_fold_class_needs_a_valid_cath_code_that_the_model_knows():
    [out] = adapter().generate([seq(80)], {"mode": "fold_class"})
    assert out.status == "error" and "cath_code" in out.error
    [out] = adapter().generate([seq(80)], {"mode": "fold_class", "cath_code": "3.x.40.x"})
    assert out.status == "error" and "cath_code" in out.error

    vocabulary = {"C": {"1", "2", "3"}, "A": {"3.40", "3.30"}, "T": {"3.40.50"}}
    [out] = adapter(vocabulary=vocabulary).generate([seq(80)], {"mode": "fold_class", "cath_code": "3.99.x.x"})
    assert out.status == "error" and "no A-level class '3.99'" in out.error
    [out] = adapter(vocabulary=vocabulary).generate([seq(80)], {"mode": "fold_class", "cath_code": "3.40.x.x"})
    assert out.status == "ok"


@pytest.mark.parametrize("code, prefix", [("1.x.x.x", "1"), ("2.60.x.x", "2.60"), ("3.90.870.x", "3.90.870")])
def test_cath_prefixes(code, prefix):
    assert cath_prefix(code) == prefix


@pytest.mark.parametrize("code", ["3", "3.40.50.300", "x.x.x.x", "0.x.x.x", "3.x.40.x", "alpha"])
def test_cath_codes_that_are_not_c_a_t_levels_are_refused(code):
    with pytest.raises(ItemError):
        cath_prefix(code)


def test_motif_scaffolding_is_the_default_for_a_structure_and_uses_the_motif_model():
    item = SequenceRecord("3", structure=MOTIF)
    assert check_mode({}, item) == "motif_scaffolding"
    fake = adapter()
    [out] = fake.generate([item], {"contigs": "10-20/A13-16/10-20", "motif_min_length": 40, "motif_max_length": 60, "segment_order": "A"})
    [job] = fake.sampler.jobs
    assert job.ckpt == CHECKPOINTS["motif"] and job.nres is None
    assert job.motif == {"pdb": MOTIF, "contigs": "10-20/A13-16/10-20", "min_length": 40, "max_length": 60, "segment_order": "A"}
    assert out.parent_id == "3"


def test_motif_scaffolding_needs_contigs_a_structure_and_sane_contigs():
    [out] = adapter().generate([SequenceRecord("3", structure=MOTIF)], {})
    assert out.status == "error" and "contigs" in out.error
    [out] = adapter().generate([seq(60)], {"mode": "motif_scaffolding", "contigs": "10-20/A1-5"})
    assert out.status == "error" and "structure" in out.error
    for bad in ("10-20/20", "10-20/I5/10", "a5", "10-/A5", "10-20/A5/x"):   # no motif piece, chain I (upstream crashes on it), junk
        with pytest.raises(ItemError):
            check_contigs(bad)
    check_contigs("10-20/A14-25/15-30/B3")


def test_upstream_refusing_the_contigs_is_an_item_error_for_a_motif_only():
    item = SequenceRecord("3", structure=MOTIF)
    [out] = adapter(fail=ValueError("No Motif combinations")).generate([item], {"contigs": "5/A13-16/5", "motif_min_length": 90})
    assert out.status == "error" and "refused this motif" in out.error
    with pytest.raises(ValueError, match="No Motif"):
        list(adapter(fail=ValueError("No Motif combinations")).generate([seq(60)], {}))


def test_motif_scaffolding_scores_how_well_the_motif_residues_are_kept():
    # realized contig 2/A3-6/1: the 4 motif residues sit at positions 3-6 of the generated 7-residue backbone
    generated = backbone([(50, 0, 0), (60, 0, 0), (0, 0, 0), (3.8, 0, 0), (3.8, 3.8, 0), (7.6, 3.8, 1), (9, 9, 9)])
    assert motif_rmsd(generated, MOTIF, "2/A13-16/1", "2/A3-6/1") == pytest.approx(0.0, abs=1e-6)   # same shape, any pose: 0

    bent = backbone([(0, 0, 0), (3.8, 0, 0), (3.8, 3.8, 0), (7.6, 3.8, 6)])   # last residue 5 A off the motif's z
    assert motif_rmsd(bent, MOTIF, "A13-16", "A1-4") > 1.0


def test_the_motif_rmsd_is_none_when_the_pieces_do_not_line_up():
    assert motif_rmsd(PDB, MOTIF, "A13-16", "A1-4") is None            # the generated backbone has 3 residues only
    assert motif_rmsd(MOTIF, MOTIF, "A99-102", "A1-4") is None          # the motif PDB has no residues 99-102
    assert motif_rmsd(MOTIF, MOTIF, "A13-14", "A1-2") is None           # fewer than 3 residues: a pose, not a shape


def test_a_motif_sample_carries_its_rmsd_score_when_the_realized_contig_is_known():
    item = SequenceRecord("3", structure=MOTIF)
    [out] = adapter(contig="A1-4").generate([item], {"contigs": "A13-16"})   # PDB (3 residues) is too short for 4: no score
    assert out.scores == []
    fake = adapter(contig="A1-3")
    [out] = fake.generate([SequenceRecord("3", structure=backbone([(0, 0, 0), (3.8, 0, 0), (7.6, 0, 0)], first=13))], {"contigs": "A13-15"})
    assert [(s.metric, round(s.value, 6)) for s in out.scores] == [("proteina_motif_rmsd", 0.0)]


def test_motif_pieces_in_order():
    assert motif_pieces("10-20/A14-25/15-30/B3") == [("A", 14, 25), ("B", 3, 3)]


def test_out_of_gpu_memory_is_an_item_error_other_runtime_errors_stop_the_run():
    [out] = adapter(fail=RuntimeError("CUDA out of memory. Tried to allocate 2 GiB")).generate([seq(250)], {})
    assert out.status == "error" and "GPU memory" in out.error
    with pytest.raises(RuntimeError, match="boom"):
        list(adapter(fail=RuntimeError("boom")).generate([seq(60)], {}))


def test_a_bad_item_is_an_item_error_and_the_next_item_still_runs():
    outs = list(adapter().generate([SequenceRecord("1", ""), SequenceRecord("2", "G" * 60)], {}))
    assert outs[0].status == "error" and outs[0].item_id == "1" and "length" in outs[0].error
    assert outs[1].parent_id == "2"


@pytest.mark.parametrize("params, message", [({"mode": "nope"}, "use one of"), ({"num_samples": 0}, "at least 1"),
                                             ({"sampling": "euler"}, "sde or ode")])
def test_an_unknown_mode_and_bad_params_break_the_whole_run(params, message):
    with pytest.raises(ValueError, match=message):
        list(adapter().generate([seq(60)], params))


def test_autoguidance_uses_the_400m_model_with_its_weak_self_and_the_ode_by_default():
    fake = adapter()
    outs = list(fake.generate([seq(120)], {"mode": "autoguidance", "num_samples": 3}))

    [job] = fake.sampler.jobs
    assert (job.mode, job.ckpt, job.ckpt_ag) == ("autoguidance", CHECKPOINTS["400m"], CHECKPOINTS["weak"])
    assert (job.autoguidance_ratio, job.guidance_weight, job.sampling_mode, job.cath_code, job.nres) == (1.0, 2.0, "vf", None, 120)
    assert [(o.status, o.parent_id) for o in outs] == [("ok", "1")] * 3


def test_autoguidance_takes_a_guidance_weight_the_sde_and_optionally_a_cath_code():
    job = build_job("autoguidance", seq(100), {"guidance_weight": 3, "sampling": "sde", "cath_code": "3.40.x.x"})
    assert (job.guidance_weight, job.sampling_mode, job.cath_code) == (3.0, "sc", "3.40.x.x")
    with pytest.raises(ItemError, match="cath_code"):
        build_job("autoguidance", seq(100), {"cath_code": "3.x.40.x"})
    with pytest.raises(ItemError, match="50-256"):
        build_job("autoguidance", seq(300), {})


def test_other_modes_never_use_the_weak_model():
    for mode in ("unconditional", "fold_class", "long_chain"):
        job = build_job(mode, seq(400 if mode == "long_chain" else 100), {"cath_code": "1.x.x.x"})
        assert (job.ckpt_ag, job.autoguidance_ratio) == (None, 0.0)


@pytest.mark.parametrize("length, ok", [(299, False), (300, True), (800, True), (801, False), (200, False)])
def test_long_chain_covers_300_to_800_residues_with_its_own_model_and_one_sample_at_a_time(length, ok):
    if ok:
        job = build_job("long_chain", seq(length), {})
        assert (job.ckpt, job.nres, job.max_batch, job.noise_scale, job.sampling_mode) == (CHECKPOINTS["long"], length, 1, 0.35, "sc")
    else:
        with pytest.raises(ItemError, match="300-800"):
            build_job("long_chain", seq(length), {})


def test_long_chain_params_can_be_overridden():
    job = build_job("long_chain", seq(500), {"max_batch": 2, "noise_scale": 0.5, "sampling": "ode"})
    assert (job.max_batch, job.noise_scale, job.sampling_mode) == (2, 0.5, "vf")


def test_the_big_models_load_on_first_use_not_at_startup():
    from proteina.adapter import LAZY
    assert {CHECKPOINTS[key] for key in LAZY} == {CHECKPOINTS["400m"], CHECKPOINTS["weak"], CHECKPOINTS["long"]}


def test_residue_count_counts_ca_atoms():
    assert residue_count(PDB) == 3
