"""The device a torch model runs on, and how /metadata and the runner's warning use it. A fake torch stands in:
no torch, GPU or weights are needed."""

import logging
import sys
import types

import pytest

from protops_model_harness import CONTRACT_VERSION, ModelInfo, pick_device
from protops_model_harness.app import metadata_of
from protops_model_harness.device import device_report

from .mock_adapter import ScoreLengthAdapter


def fake_torch(monkeypatch, *, cuda: bool | None):
    """`cuda` True/False = torch with/without a GPU; None = torch not installed."""
    if cuda is None:
        monkeypatch.setitem(sys.modules, "torch", None)   # `import torch` raises ImportError
        return
    torch = types.ModuleType("torch")
    torch.cuda = types.SimpleNamespace(is_available=lambda: cuda)
    monkeypatch.setitem(sys.modules, "torch", torch)


@pytest.mark.parametrize("cuda, device", [(True, "cuda"), (False, "cpu"), (None, "cpu")])
def test_pick_device_is_cuda_only_when_torch_sees_a_gpu(monkeypatch, cuda, device):
    fake_torch(monkeypatch, cuda=cuda)
    assert pick_device() == device


def test_the_report_says_cuda_or_cpu_and_stays_silent_without_torch(monkeypatch):
    fake_torch(monkeypatch, cuda=True)
    assert device_report() == {"device": "cuda"}
    fake_torch(monkeypatch, cuda=False)
    assert device_report() == {"device": "cpu"}
    fake_torch(monkeypatch, cuda=None)
    assert device_report() == {}   # unknown, not "cpu": a model without torch must not trigger the runner's warning


def test_metadata_carries_the_device_without_changing_the_contract(monkeypatch):
    fake_torch(monkeypatch, cuda=False)
    metadata = metadata_of(ScoreLengthAdapter(), ModelInfo("m", "1"))
    assert metadata["device"] == "cpu" and metadata["contract_version"] == CONTRACT_VERSION


def test_describe_device_names_the_gpu_and_its_peak_memory_or_says_cpu(monkeypatch):
    from protops_model_harness import describe_device

    fake_torch(monkeypatch, cuda=True)
    cuda = sys.modules["torch"].cuda
    cuda.get_device_name = lambda index: "Tesla T4"
    cuda.max_memory_allocated = lambda: 3120 * 2**20
    assert describe_device() == "cuda: Tesla T4, 3120 MiB peak allocated"
    fake_torch(monkeypatch, cuda=False)
    assert describe_device() == "cpu"
    fake_torch(monkeypatch, cuda=None)
    assert "no torch" in describe_device()


def test_a_finished_task_logs_its_device_and_time(monkeypatch, caplog):
    from protops_core import SequenceRecord
    from protops_model_harness.job import Job

    fake_torch(monkeypatch, cuda=False)
    job = Job(total_expected=1)
    with caplog.at_level(logging.INFO, logger="protops_model_harness.job"):
        job.run(lambda items, params: iter([SequenceRecord("1", "MK")]), [SequenceRecord("1", "MK")], {})
    assert any("1 items" in r.getMessage() and r.getMessage().endswith("on cpu") for r in caplog.records)
