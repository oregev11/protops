"""protops-model-harness — the shared layer every model image runs.

A model image has two layers:

- **Layer 1, this package** — identical in every image, written and
  tested once. It turns a model into a small HTTP service that speaks
  protops's fixed 4-endpoint contract (`/health`, `/metadata`, `/run`,
  `/results`). It knows nothing about any specific model.
- **Layer 2, the adapter** — one small class per model
  (`models/<name>/adapter.py`) with `load()` and one `@task` method per
  task it supports. See `adapter.py`.

The only file that touches both layers is the model's `main.py`::

    from protops_model_harness import ModelInfo, serve
    serve(MyAdapter(), ModelInfo(name="my-model", version="1.0"))

It isn't pip-installed. Model Dockerfiles copy this folder and
`src/protops_core` into the image and set `PYTHONPATH` (see
`models/README.md`). It must never import
platform code (DB, storage), which a test enforces. See README.md for a
diagram.

Modules, in the order a request flows through them:

- `server.py` — `serve()`: the entry point `main.py` calls.
- `app.py` — `create_app()`: the FastAPI app with the 4 endpoints.
- `job.py` — `Job`: runs the adapter and pages out its results.
- `adapter.py` — `ModelAdapter` + `@task`: the interface a model implements.
- `contract.py` — the wire shapes and `CONTRACT_VERSION`, shared with
  the platform side (protops-compute / orchestrator).
"""

from protops_model_harness.adapter import ModelAdapter, task
from protops_model_harness.app import create_app
from protops_model_harness.device import describe_device, pick_device
from protops_model_harness.contract import CONTRACT_LABEL, CONTRACT_VERSION, SUPPORTED_CONTRACTS, contract_problem, DEFAULT_PREP, ModelInfo, ResultsPage, RunRequest
from protops_model_harness.server import serve

__all__ = ["CONTRACT_LABEL", "CONTRACT_VERSION", "SUPPORTED_CONTRACTS", "contract_problem", "DEFAULT_PREP", "ModelAdapter", "ModelInfo", "describe_device", "pick_device", "ResultsPage", "RunRequest", "create_app", "serve",
           "task"]
