"""openfold3's task method with a fake model: no torch, no weights, no Docker (models/README.md).
The real model is exercised by `scripts/smoke_model.sh openfold3`."""

import json
import subprocess
import sys
import types

import pytest

from openfold3 import adapter as module
from openfold3.adapter import Fold, Openfold3Adapter, build_queries, msa_problem, msa_query_row, runner_yaml
from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods


class FakeOpenfold3(Openfold3Adapter):
    """Folds every sequence into a one-line "PDB" (a failure reason for sequences starting with Z) and records its calls."""

    def __init__(self):
        self.calls = []
        self.msas = []

    def load(self) -> None:
        pass

    def predict(self, sequences, num_samples, seed, low_mem, msa=None):
        self.calls.append((list(sequences), num_samples, seed, low_mem))
        self.msas.append(msa)
        return ["CUDA out of memory" if s.startswith("Z") else Fold(f"ATOM fold-of-{s}", 91.5, 0.8) for s in sequences]


def scores(record: SequenceRecord) -> dict[str, float]:
    return {s.metric: s.value for s in record.scores}


def test_the_adapter_declares_generate_only():
    assert list(task_methods(FakeOpenfold3())) == ["generate"]


def test_a_fold_keeps_the_input_item_id_so_no_second_sequence_is_created():
    [out] = FakeOpenfold3().generate([SequenceRecord("7", "MKTAYIAK")], {})

    assert out.item_id == "7" and out.parent_id is None and out.sequence is None  # the contract (module docstring)
    assert (out.structure, out.structure_format) == ("ATOM fold-of-MKTAYIAK", "pdb")
    assert scores(out) == {"openfold3_plddt_mean": 91.5, "openfold3_ptm": 0.8}


def test_params_reach_the_model_as_numbers_with_defaults():
    model = FakeOpenfold3()
    list(model.generate([SequenceRecord("1", "MK")], {}))
    list(model.generate([SequenceRecord("1", "MK")], {"num_samples": "5", "seed": 7, "low_mem": "true"}))

    assert [c[1:] for c in model.calls] == [(1, 0, False), (5, 7, True)]


A3M = ">query\nMKTAYIAKQR\n>hit1\nMKTA-IAKQR\n>hit2\nMKsTAYIAKQ-\n"   # the first row is the query; `s` is a lowercase insertion


def test_the_msa_param_reaches_every_chunk_and_no_msa_is_the_default():
    model = FakeOpenfold3()
    list(model.generate([SequenceRecord("1", "MKTAYIAKQR")], {}))
    list(model.generate([SequenceRecord("1", "MKTAYIAKQR"), SequenceRecord("2", "MKTAYIAKQW")], {"msa": A3M}))

    assert model.msas == [None, A3M]


def test_a_sequence_the_msa_does_not_fit_is_an_item_error_and_is_not_folded():
    model = FakeOpenfold3()
    out = list(model.generate([SequenceRecord("1", "MKTAYIAKQR"), SequenceRecord("2", "MKTAYIAKQRR"),
                               SequenceRecord("3", "WWWWWWWWWW"), SequenceRecord("4", "MKTAYIAKQW")], {"msa": A3M}))

    assert [o.status for o in out] == ["ok", "error", "error", "ok"]   # 4 is one point mutant: fine
    assert "this sequence 11" in out[1].error and "0 of 10" in out[2].error
    assert model.calls[0][0] == ["MKTAYIAKQR", "MKTAYIAKQW"]


def test_an_msa_that_is_not_a3m_stops_the_run():
    with pytest.raises(ValueError, match="not an a3m"):
        list(FakeOpenfold3().generate([SequenceRecord("1", "MK")], {"msa": "MKTAYIAK"}))


def test_an_msa_that_is_not_text_stops_the_run_with_the_param_name():
    with pytest.raises(ValueError, match="msa must be an a3m text"):
        list(FakeOpenfold3().generate([SequenceRecord("1", "MK")], {"msa": 3}))


def test_the_msa_query_row_is_the_first_row_without_gaps_or_insertions():
    assert msa_query_row(A3M) == "MKTAYIAKQR"
    assert msa_query_row(">q\nMK-TaY\n") == "MKTY"


def test_msa_problem_follows_openfolds_rule_of_one_mismatch_or_90_percent():
    row = "M" * 20
    assert msa_problem("M" * 20, row) is None
    assert msa_problem("M" * 19 + "A", row) is None                      # one mismatch
    assert msa_problem("M" * 18 + "AA", row) is None                    # 18 of 20 = exactly 90%: still allowed
    assert msa_problem("M" * 17 + "AAA", row).startswith("only 17 of 20")


def test_queries_carry_the_one_msa_file_to_every_chain_or_none():
    plain, with_msa = build_queries(["MK", "MR"], None), build_queries(["MK", "MR"], "/x/msa.a3m")

    assert plain["queries"]["s1"] == {"use_msas": False, "chains": [{"molecule_type": "protein", "chain_ids": "A", "sequence": "MR"}]}
    assert [q["use_msas"] for q in with_msa["queries"].values()] == [True, True]
    assert [q["chains"][0]["main_msa_file_paths"] for q in with_msa["queries"].values()] == ["/x/msa.a3m"] * 2


def test_zero_samples_stop_the_run():
    with pytest.raises(ValueError, match="at least 1"):
        list(FakeOpenfold3().generate([SequenceRecord("1", "MK")], {"num_samples": 0}))


def test_item_errors_keep_their_place_and_the_run_carries_on():
    out = list(FakeOpenfold3().generate([
        SequenceRecord("1", None, structure="ATOM …"), SequenceRecord("2", "ZZZ"), SequenceRecord("3", "MK")], {}))

    assert [o.item_id for o in out] == ["1", "2", "3"]
    assert (out[0].status, out[0].error) == ("error", "openfold3 folds sequences; this item has none")
    assert out[1].status == "error" and "no structure" in out[1].error and "CUDA out of memory" in out[1].error
    assert out[2].status == "ok" and out[2].structure == "ATOM fold-of-MK"


def test_sequences_are_folded_in_chunks(monkeypatch):
    monkeypatch.setattr(module, "CHUNK", 2)
    model = FakeOpenfold3()
    out = list(model.generate([SequenceRecord(str(i), "M" * (i + 1)) for i in range(5)], {}))

    assert [len(c[0]) for c in model.calls] == [2, 2, 1] and [o.item_id for o in out] == list("01234")


def write_sample(folder, name, seed, sample, ranking, plddt, ptm, pdb):
    """One sample the way run_openfold lays it out: <out>/<name>/seed_<seed>/<name>_seed_<seed>_sample_<n>_*."""
    out = folder / "out" / name / f"seed_{seed}"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{name}_seed_{seed}_sample_{sample}"
    (out / f"{stem}_model.pdb").write_text(pdb)
    (out / f"{stem}_confidences_aggregated.json").write_text(
        json.dumps({"avg_plddt": plddt, "ptm": ptm, "sample_ranking_score": ranking}))


def test_read_takes_the_best_ranked_sample(tmp_path):
    write_sample(tmp_path, "s0", 0, 1, 0.50, 60.0, 0.4, "ATOM weak")
    write_sample(tmp_path, "s0", 0, 2, 0.90, 88.0, 0.9, "ATOM best")

    assert Openfold3Adapter.read(str(tmp_path), "s0", 0) == Fold("ATOM best", 88.0, 0.9)
    assert Openfold3Adapter.read(str(tmp_path), "s1", 0) is None
    assert Openfold3Adapter.read(str(tmp_path), "s0", 1) is None   # another seed's folder is not this run's


def test_the_runner_config_picks_the_cpu_or_gpu_kernels():
    gpu, cpu = runner_yaml(3, False, on_gpu=True), runner_yaml(3, False, on_gpu=False)

    assert "seeds: [3]" in gpu and "structure_format: pdb" in gpu and "use_triton_triangle_kernels: true" in gpu
    assert "accelerator" not in gpu and "low_mem" not in gpu
    assert "accelerator: cpu" in cpu and "use_triton_triangle_kernels: false" in cpu
    assert "presets: [predict, low_mem]" in runner_yaml(0, True, on_gpu=True)


def test_the_command_is_offline_and_cannot_see_the_wrapper_folder(monkeypatch):
    seen = {}

    def run(command, **kwargs):
        seen.update(command=command, env=kwargs["env"], query=json.load(open(command[3])))
        raise subprocess.CalledProcessError(1, command, stderr="CUDA out of memory\n")

    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False)))
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("PYTHONPATH", "/app")   # /app/openfold3 is this wrapper: it would hide the real openfold3 package
    model = Openfold3Adapter()
    model.checkpoint = "/opt/openfold3/weights.pt"
    with pytest.raises(RuntimeError, match="exit 1.*CUDA out of memory"):
        model.predict(["MKT"], num_samples=2, seed=0, low_mem=False)

    command = seen["command"]
    assert "PYTHONPATH" not in seen["env"]
    assert command[command.index("--inference-ckpt-path") + 1] == "/opt/openfold3/weights.pt"   # by path: nothing is downloaded
    assert command[command.index("--use-msa-server") + 1] == "False"
    assert command[command.index("--num-diffusion-samples") + 1] == "2"
    assert seen["query"]["queries"]["s0"] == {"use_msas": False, "chains": [
        {"molecule_type": "protein", "chain_ids": "A", "sequence": "MKT"}]}


def test_predict_writes_the_msa_as_an_a3m_file_and_points_every_query_at_it(monkeypatch):
    seen = {}

    def run(command, **kwargs):
        query = json.load(open(command[3]))
        paths = {q["chains"][0]["main_msa_file_paths"] for q in query["queries"].values()}
        seen.update(query=query, paths=paths, text=open(next(iter(paths))).read(), command=command)
        raise subprocess.CalledProcessError(1, command, stderr="stop here\n")   # the folder is gone after this: read what we need now

    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False)))
    monkeypatch.setattr(subprocess, "run", run)
    model = Openfold3Adapter()
    model.checkpoint = "w.pt"
    with pytest.raises(RuntimeError):
        model.predict(["MKTAYIAKQR", "MKTAYIAKQW"], num_samples=1, seed=0, low_mem=False, msa=A3M)

    [path] = seen["paths"]
    assert path.endswith("/colabfold_main.a3m") and seen["text"] == A3M           # the .a3m extension picks OpenFold3's parser, the stem its MSA slot (it refuses unknown names)
    assert all(q["use_msas"] for q in seen["query"]["queries"].values())
    assert seen["command"][seen["command"].index("--use-msa-server") + 1] == "False"   # a given MSA stays a local file: no server


def test_without_an_error_log_the_reason_is_the_end_of_stderr(tmp_path):
    assert "MsaValidationError: bad msa" in Openfold3Adapter.failure_reason(str(tmp_path), "Traceback\nMsaValidationError: bad msa\n")
    assert Openfold3Adapter.failure_reason(str(tmp_path)).endswith("no error log")


def test_load_needs_the_baked_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("OPENFOLD_CKPT", raising=False)
    (tmp_path / "other.pt").write_text("x")   # some other .pt must not be picked up
    with pytest.raises(RuntimeError, match="no OpenFold3 checkpoint"):
        Openfold3Adapter().load()

    (tmp_path / module.CHECKPOINT).write_text("x")
    model = Openfold3Adapter()
    model.load()
    assert model.checkpoint == str(tmp_path / module.CHECKPOINT)   # the named file, not the first .pt found


def test_the_checkpoint_can_be_pointed_at_with_an_env_var(tmp_path, monkeypatch):
    weights = tmp_path / "mine.pt"
    weights.write_text("x")
    monkeypatch.setenv("OPENFOLD_CKPT", str(weights))
    model = Openfold3Adapter()
    model.load()
    assert model.checkpoint == str(weights)


def test_one_failed_query_keeps_its_reason_and_the_other_folds(tmp_path, monkeypatch):
    """run_openfold logs a failed query (out of memory on a small GPU) and exits 0: the reason is only in its error log."""
    def run(command, **kwargs):
        folder = tmp_path
        write_sample(folder, "s0", 0, 1, 0.9, 88.0, 0.9, "ATOM ok")
        (folder / "out" / "logs").mkdir(parents=True)
        (folder / "out" / "logs" / "predict_err_rank0.log").write_text("Traceback ...\ntorch.OutOfMemoryError: CUDA out of memory\n")
        return types.SimpleNamespace(stderr="")

    class Folder:   # makes predict() work in tmp_path instead of a throwaway directory
        def __enter__(self): return str(tmp_path)
        def __exit__(self, *exc): return False

    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True)))
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(module.tempfile, "TemporaryDirectory", Folder)
    model = Openfold3Adapter()
    model.checkpoint = "/opt/openfold3/weights.pt"

    out = list(model.generate([SequenceRecord("1", "MK"), SequenceRecord("2", "MKT")], {}))

    assert (out[0].status, out[0].structure) == ("ok", "ATOM ok")
    assert out[1].status == "error" and "OutOfMemoryError: CUDA out of memory" in out[1].error
