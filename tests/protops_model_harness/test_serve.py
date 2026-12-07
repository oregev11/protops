"""serve(): fail fast on a non-adapter, load before listening."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import protops_model_harness

from protops_model_harness import ModelInfo, serve
from protops_model_harness import server as serve_module

from .mock_adapter import ScoreLengthAdapter

INFO = ModelInfo(name="mock-score", version="0.1.0")


def test_loads_model_before_starting_server(monkeypatch):
    adapter = ScoreLengthAdapter()
    started = {}

    def fake_run(app, host, port):
        started.update(loaded=adapter.loaded, port=port)

    monkeypatch.setattr(serve_module.uvicorn, "run", fake_run)
    serve(adapter, INFO, port=9001)

    assert started == {"loaded": True, "port": 9001}


def test_metadata_only_prints_the_metadata_and_never_loads_or_listens(monkeypatch, capsys):
    adapter = ScoreLengthAdapter()
    monkeypatch.setenv("PROTOPS_METADATA_ONLY", "1")
    monkeypatch.setattr(serve_module.uvicorn, "run", lambda *a, **k: pytest.fail("server started"))

    serve(adapter, ModelInfo(name="mock-score", version="0.1.0", prep=[{"step": "strip_gaps"}]))

    printed = json.loads(capsys.readouterr().out)
    assert not adapter.loaded
    assert printed == {"name": "mock-score", "version": "0.1.0", "tasks": ["score"],
                       "prep": [{"step": "strip_gaps"}], "contract_version": protops_model_harness.CONTRACT_VERSION}


def test_non_adapter_fails_before_load(monkeypatch):
    monkeypatch.setattr(serve_module.uvicorn, "run", lambda *a, **k: pytest.fail("server started"))
    with pytest.raises(TypeError):
        serve(object(), INFO)


def test_harness_imports_nothing_from_the_platform():
    """Model images ship only protops_core + the harness, so importing
    it must not drag in DB/storage code."""
    code = (
        "import json, sys, protops_model_harness; "
        "print(json.dumps(sorted({m.split('.')[0] for m in sys.modules})))"
    )
    src = Path(protops_model_harness.__file__).parents[1]
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, check=True, env={**os.environ, "PYTHONPATH": str(src)},
    )
    top_level = set(json.loads(out.stdout))
    platform = {m for m in top_level if m.startswith("protops_")} | (top_level & {"sqlalchemy", "boto3"})
    assert platform == {"protops_core", "protops_model_harness"}
