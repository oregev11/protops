# protops-model-harness

The shared layer inside every protops **model image**. It turns any model
into a small HTTP service that speaks protops's fixed 4-endpoint contract,
so the rest of protops can run every model the same way, whatever its
dependencies.

A model image has two layers:

| Layer | Where | What it is |
|---|---|---|
| 1. **Harness** (this package) | `src/protops_model_harness/` | The same in every image: HTTP server, paging, error handling, contract version. Written and tested once. |
| 2. **Adapter** | `models/<name>/adapter.py` | The only per-model code: a class with `load()` and one `@task` method per task it does. |

The model's `main.py` is the one file that joins them:

```python
# models/mock_model/main.py
from mock_model.adapter import MockAdapter
from protops_model_harness import ModelInfo, serve

serve(MockAdapter(), ModelInfo(name="mock-model", version="0.2.0"))  # its tasks (score, generate) come from @task methods
```

## Architecture

```mermaid
flowchart LR
    %% ===== INPUT =====
    Orch["🔁 protops-orchestrator<br/>+ protops-compute"]

    %% ===== APPLICATION: the model container =====
    subgraph Container["🐳 Model container (one per run)"]
        direction LR
        subgraph Harness["Layer 1: protops_model_harness"]
            Server["⚙️ server.py<br/>serve()"]
            App["🌐 app.py<br/>/health · /metadata<br/>/run · /results"]
            Job["⚙️ job.py<br/>Job: run + page"]
            Contract["📄 contract.py<br/>CONTRACT_VERSION · ModelInfo<br/>ResultsPage"]
        end
        subgraph Model["Layer 2: models/&lt;name&gt;/"]
            Main["📄 main.py<br/>serve(Adapter(), ModelInfo)"]
            Adapter["🧬 adapter.py<br/>load() · @task methods"]
        end
        %% ===== DATA =====
        Buffer[("📦 Unacknowledged results<br/>(in memory)")]
    end

    %% ===== EXTERNAL =====
    Weights["☁️ Model code + weights<br/>(baked into the image)"]

    %% ===== FLOW =====
    Main --> Server
    Server --> App
    Orch -->|HTTP| App
    App --> Job
    App -.-> Contract
    Job -->|the run's @task method| Adapter
    Adapter --> Weights
    Job --> Buffer

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class Server,App,Job,Contract,Main,Adapter app
    class Buffer data
    class Weights external
    class Orch client
```

## One run, end to end

```mermaid
sequenceDiagram
    participant C as protops-compute
    participant O as protops-orchestrator
    participant H as Harness (app.py + job.py)
    participant A as Adapter

    Note over H,A: container starts: serve() → adapter.load() → port opens
    C->>H: GET /health
    H-->>C: 200 (model is loaded)
    C->>H: GET /metadata
    H-->>C: name, version, tasks, contract_version
    C->>H: POST /run {task, items, params}
    H-->>C: 202 Accepted (422 if the model doesn't declare the task)
    H->>A: the task's method(items, params) on a background thread
    loop until done: true
        A-->>H: yield SequenceRecord (as each is ready)
        O->>H: GET /results?since=cursor
        H-->>O: items, next_cursor, done, produced_count
        Note over O: saves the page to the DB,<br/>then asks since=next_cursor<br/>(the harness frees older items)
    end
    O->>C: teardown
```

## The contract

| Endpoint | Returns | Notes |
|---|---|---|
| `GET /health` | 200 | The model is loaded before the port opens, so there's no "loading" state. |
| `GET /metadata` | `{name, version, tasks, prep, contract_version, device}` | `tasks` is read from the adapter's `@task` methods; `prep` is the model's bleaching recipe from `ModelInfo` (default: `strip_gaps → reject_outside_alphabet`); `contract_version` (2) is added by the harness; adapters never see it. `device` (`cuda` / `cpu`) is what `pick_device()` answers in this image; left out when the image has no torch. It is additive, so the contract stays at 2; `start_job` warns in the run log when a run asked for a GPU and the model says `cpu`. |
| `POST /run` | 202 | The body is `{task, items, params}`. A task the model doesn't declare gets 422. **One job per container**; a second call gets 409. |
| `GET /results?since=<cursor>` | `{items, next_cursor, done, produced_count, total_expected}` | Up to 500 items per page. `since=X` frees everything before X. |

**When things go wrong:**
- Before `/run`, `/results` returns 409.
- A bad or older cursor returns 400.
- If the adapter crashes, the items it already produced still page out,
  but the page says `done: false`. The next poll then returns **500**,
  and the orchestrator counts repeated 5xx as a crashed run.

## Writing an adapter

A plain class, no inheritance: `load()` once, then one method per task,
marked with `@task("<name>")` (a registered task: `generate`, `score`;
`protops_core.tasks`). A model that does both, like ESM-IF, has two
methods sharing the loaded weights.

```python
from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import task

class LengthScorer:
    def load(self) -> None:
        pass  # load weights here: runs once, before the port opens

    @task("score")
    def score(self, items, params):
        for item in items:  # yield each result as soon as it's ready
            yield SequenceRecord(item_id=item.item_id,
                                 scores=[ScoreValue("length", len(item.sequence))])
```

`/metadata`'s `tasks` is built from the `@task` methods, so a model can't
claim a task it doesn't implement, and an unregistered task name fails as
soon as the adapter module is imported.

What each result should look like:

- **Score model:** keep the input's `item_id` and fill in `scores`.
- **Generate model:** set `item_id=None`, the new `sequence`, and
  `parent_id` = the input's `item_id` (the wire field is unchanged; the orchestrator
  stores it as that item).
- **One bad item:** yield it with `status="error"` and an `error` message.
- **The whole run fails:** raise.

`adapter.py`'s docstring has the full rules.

## How it gets into an image

It's copied, not pip-installed. Each model Dockerfile is built from the
repo root:

```dockerfile
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt   # fastapi, uvicorn
```

The harness must never import platform code (DB, storage), since model
images don't contain it. `test_harness_imports_nothing_from_the_platform`
enforces this.

## Try it / test it

```bash
# unit tests: no Docker, no DB
pipenv run pytest tests/protops_model_harness -q

# serve a toy "score by length" model on :8765 (from the repo root)…
PYTHONPATH=src pipenv run python -c "
from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import ModelInfo, serve, task
class LengthAdapter:
    def load(self): pass
    @task('score')
    def score(self, items, params):
        for i in items:
            yield SequenceRecord(item_id=i.item_id, scores=[ScoreValue('length', float(len(i.sequence)))])
serve(LengthAdapter(), ModelInfo(name='length', version='0.1'), port=8765)
"

# …then, in another terminal, walk the contract
curl localhost:8765/health
curl localhost:8765/metadata
curl -X POST localhost:8765/run -H 'content-type: application/json' \
  -d '{"task":"score","items":[{"item_id":"s1","sequence":"MKTAYIAK"}],"params":{}}'
curl "localhost:8765/results?since=0"   # -> the item back with scores [{"metric":"length","value":8.0}]
```
