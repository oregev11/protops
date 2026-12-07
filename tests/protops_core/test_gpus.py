"""`--gpu` specs: one canonical form, counted and matched the same way
everywhere."""

from types import SimpleNamespace

import pytest

from protops_core.gpus import GpuSpecError, detect_gpus, gpu_count, gpu_matches, gpu_type_from_name, parse_gpu


@pytest.mark.parametrize("text, canonical", [
    (None, None), ("", None), ("cpu", None), ("NONE", None),
    ("any", "any"), ("ANY:1", "any"),
    ("a10g", "A10G"), ("A10G:1", "A10G"), ("a100:4", "A100:4"), ("rtx-4090", "RTX-4090"),
])
def test_gpu_specs_are_parsed_to_one_canonical_form(text, canonical):
    assert parse_gpu(text) == canonical


@pytest.mark.parametrize("text", ["A10G:0", "A10G:x", ":2", "any:2", "A10G:2:3", "a b"])
def test_bad_gpu_specs_say_what_is_expected(text):
    with pytest.raises(GpuSpecError, match="bad --gpu"):
        parse_gpu(text)


def test_gpu_count_is_what_one_shard_leases():
    assert [gpu_count(s) for s in (None, "any", "A10G", "A100:4")] == [0, 1, 1, 4]


@pytest.mark.parametrize("run, runner, ok", [
    (None, None, True), ("A10G", "A10G", True), ("A100:4", "A100:4", True),
    ("any", "T4", True), ("any", None, False), ("any", "A100:4", False),
    ("A10G", "A100", False), ("A10G", None, False), (None, "A10G", False),
])
def test_a_runner_gpu_satisfies_a_run_only_when_it_matches(run, runner, ok):
    assert gpu_matches(run, runner) is ok


def test_gpus_come_from_the_env_or_nvidia_smi_or_there_are_none():
    assert detect_gpus({"RUNNER_GPUS": "0,1", "RUNNER_GPU_TYPE": "a10g"}) == (["0", "1"], "A10G")
    assert detect_gpus({"RUNNER_GPUS": "none"}) == ([], None)

    smi = SimpleNamespace(stdout="0, NVIDIA A10G\n1, NVIDIA A10G\n")
    assert detect_gpus({}, run=lambda *a, **k: smi) == (["0", "1"], "A10G")

    def no_smi(*args, **kwargs):
        raise FileNotFoundError("nvidia-smi")
    assert detect_gpus({}, run=no_smi) == ([], None)


def test_gpu_names_become_types():
    assert gpu_type_from_name("Tesla T4") == "T4"
    assert gpu_type_from_name("NVIDIA A100-SXM4-40GB") == "A100-SXM4-40GB"
