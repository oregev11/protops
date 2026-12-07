"""`serve()` — the entry point of every model container.

Each model's `main.py` makes exactly one call::

    serve(MyAdapter(), ModelInfo(name="my-model", version="1.0"))

and the Dockerfile's `CMD` runs that `main.py`. `serve()` then:

1. **Checks the adapter's shape** (`create_app` raises `TypeError` if
   `load` is missing or there's no `@task` method). This happens first, so a broken
   adapter fails in seconds instead of after a long model load.
2. **Loads the model**: `adapter.load()`, e.g. weights onto the GPU.
3. **Opens the port** and serves the 4 endpoints with uvicorn. This
   blocks for the container's lifetime.

Because loading happens *before* the port opens, "`/health` answers"
means "the model is loaded". protops-compute waits for exactly that
before sending the batch.

**Metadata only.** With `PROTOPS_METADATA_ONLY=1`, `serve()` prints what `/metadata` would
answer (one JSON line on stdout) and returns before step 2, so nothing is loaded:
`docker run --rm -e PROTOPS_METADATA_ONLY=1 IMAGE` tells a model's recipe in about a second,
with no GPU (`protops run prep --model IMAGE`).

Port 8000 inside the container. The host-side port is chosen by whoever
runs it (`docker run -p …`, compose, or a GPU provider).
"""

import json
import logging
import os
import sys

import uvicorn

from protops_model_harness.adapter import ModelAdapter
from protops_model_harness.app import create_app, metadata_of
from protops_model_harness.contract import ModelInfo


METADATA_ONLY = "PROTOPS_METADATA_ONLY"


def serve(adapter: ModelAdapter, info: ModelInfo, host: str = "0.0.0.0", port: int = 8000) -> None:
    app = create_app(adapter, info)  # rejects a non-adapter before the slow load()
    if os.environ.get(METADATA_ONLY) == "1":
        print(json.dumps(metadata_of(adapter, info)), file=sys.stdout, flush=True)
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")  # the root logger is at WARNING: a model's INFO lines (its device) were dropped
    adapter.load()
    uvicorn.run(app, host=host, port=port)
