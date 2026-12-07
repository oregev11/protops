"""`create_app()` — the fixed 4-endpoint HTTP contract every model container serves.

It is wired around whatever `ModelAdapter` it's handed, and never
imports any model's code. `serve()` calls it; tests call it directly
with a mock adapter and FastAPI's `TestClient`, so no real model or
container is needed.

The endpoints, in the order the platform uses them:

- `GET  /health` → 200 `{"status": "ok"}`. There's no "loading" state:
  the model is loaded before the port opens (`server.py`).
- `GET  /metadata` → `{name, version, tasks, prep, contract_version}`.
  `name`, `version` and `prep` (the bleaching recipe) come from the model's `ModelInfo`; `tasks` from the
  adapter's `@task` methods; `contract_version` is added here
  (`contract.py`), so an adapter never has to know it. protops-compute
  rejects a container whose version doesn't match or whose tasks don't
  include the run's.
- `POST /run` (body: `RunRequest` = `{task, items, params}`) → 202, straight
  away. A task the model doesn't declare gets 422. The task's method runs
  on a background thread (`job.py`), so the connection isn't held open for
  the whole run. **One job per container**: a second `/run` gets 409,
  because containers are started per run and torn down after.
- `GET  /results?since=<cursor>` → one `ResultsPage` of up to
  `PAGE_SIZE` items produced since `cursor`. The orchestrator polls this
  until `done: true`.
  - Before `/run`: 409. A cursor that isn't a number, or is out of
    range: 400.
  - Asking for `since=X` also frees everything before X (see `job.py`),
    so an older cursor afterwards gets 400.
  - If the adapter crashed: the items it produced still page out
    (`done: false`), then the next poll gets **500** with the error. The
    orchestrator counts repeated 5xx as a crashed run.
"""

import threading

from fastapi import FastAPI, HTTPException

from protops_core.tasks import get_task
from protops_model_harness.adapter import ModelAdapter, task_methods
from protops_model_harness.contract import CONTRACT_VERSION, ModelInfo, ResultsPage, RunRequest
from protops_model_harness.device import device_report
from protops_model_harness.job import Job

PAGE_SIZE = 500


def metadata_of(adapter: ModelAdapter, info: ModelInfo) -> dict:
    """What `GET /metadata` answers: identity, tasks, bleaching recipe, contract version, and the torch `device`
    (`cuda` / `cpu`; absent when the image has no torch: additive, the contract version stays). Needs no
    loaded model, so `serve()` can print it without loading weights (`PROTOPS_METADATA_ONLY=1`).

    Example:
        >>> metadata_of(ScoreLengthAdapter(), ModelInfo("mock-score", "0.1.0"))["tasks"]
        ['score']
    """
    return {"name": info.name, "version": info.version, "tasks": sorted(task_methods(adapter)),
            "prep": list(info.prep), "contract_version": CONTRACT_VERSION, **device_report()}


def create_app(adapter: ModelAdapter, info: ModelInfo) -> FastAPI:
    """Build the 4-endpoint app around `adapter`; raises `TypeError` if it isn't a `ModelAdapter`
    with at least one `@task` method.

    Example:
        >>> TestClient(create_app(MyAdapter(), ModelInfo("m", "1"))).get("/metadata").json()["tasks"]
        ['score']
    """
    handlers = task_methods(adapter)

    app = FastAPI(title=f"protops model: {info.name}")
    job: Job | None = None
    start_lock = threading.Lock()

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/metadata")
    def metadata() -> dict:
        return metadata_of(adapter, info)

    @app.post("/run", status_code=202)
    def run(request: RunRequest) -> dict:
        nonlocal job
        if request.task not in handlers:
            raise HTTPException(422, f"{info.name} doesn't do {request.task!r}; its tasks: {', '.join(sorted(handlers))}")
        with start_lock:
            if job is not None:
                raise HTTPException(409, "this container already ran a job; each run needs a fresh container (e.g. docker restart <container>)")
            one_each = get_task(request.task).one_output_per_item
            job = Job(total_expected=len(request.items) if one_each else None)
        threading.Thread(target=job.run, args=(handlers[request.task], request.items, request.params),
                         daemon=True).start()
        return {"status": "accepted"}

    @app.get("/results")
    def results(since: str = "0") -> ResultsPage:  # str, not int: a bad cursor must be our 400, not FastAPI's 422
        if job is None:
            raise HTTPException(409, "no job started — POST /run first")
        try:
            page = job.page(int(since), PAGE_SIZE)
        except ValueError as exc:
            raise HTTPException(400, f"bad cursor {since!r}: {exc}") from None
        if job.failed and not page.items:
            # Everything the failed run produced has been handed out: report the
            # failure as a 5xx so the orchestrator's crash detection handles it.
            raise HTTPException(500, f"model run failed: {job.error}")
        return page

    return app
