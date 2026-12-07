"""A run that rented a GPU for a model that sees none says so in the run log (it would bill the GPU for CPU work)."""

import logging
from types import SimpleNamespace

import pytest

from protops_job_maker.start import warn_if_gpu_unused

RUN_ON_T4 = SimpleNamespace(hid="RUN-3", gpu="T4")
CPU_RUN = SimpleNamespace(hid="RUN-4", gpu=None)


def warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_a_gpu_run_whose_model_reports_cpu_gets_a_warning_naming_the_run_and_the_gpu(caplog):
    warn_if_gpu_unused(RUN_ON_T4, {"device": "cpu"})
    [message] = warnings(caplog)
    assert "RUN-3" in message and "T4" in message and "CPU" in message


@pytest.mark.parametrize("run, metadata", [
    (RUN_ON_T4, {"device": "cuda"}),   # the model uses it
    (RUN_ON_T4, {}),                   # unknown (no torch in the image): no false alarm
    (CPU_RUN, {"device": "cpu"}),      # nothing was asked for
])
def test_no_warning_when_the_gpu_is_used_unknown_or_not_wanted(caplog, run, metadata):
    warn_if_gpu_unused(run, metadata)
    assert warnings(caplog) == []
