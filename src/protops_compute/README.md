# protops_compute: where model containers run

`Compute` doesn't start containers itself. It asks a `ComputeProvider` for the
URL of a **running** model container, waits until that container is healthy,
checks that it speaks our contract and does the run's task, and then hands it the
run's batch. Whether anything actually gets *started* is up to the provider.
The module also gives the rest of protops one typed client (`ModelClient`) for
the container's 4 endpoints.

> **Two providers.** `EndpointProvider` (an existing endpoint) and
> `LocalDockerProvider` (the model as a sibling container; see below).
> `EndpointProvider`: You start the container yourself (e.g.
> `docker compose up mock-model`) and pass its URL (`--model-endpoint`).
> Its `provision` returns that URL whatever the image name, and `teardown` leaves
> the container running. Cloud GPUs are not a provider: they are a runner
> *launcher* (SkyPilot).

## `LocalDockerProvider`: the model next to its runner

A runner starts each shard's model through the host's Docker socket, pinned to the
GPUs it leased (none for a CPU run; several for e.g. `A100:4`). The same code runs on a laptop, a lab box and a cloud VM. There is one
provider per shard, and its container name is deterministic, so a takeover runner can
**adopt** a model that is still running.

```python
from protops_compute import Compute, JobSpec, LocalDockerProvider, container_name_for
provider = LocalDockerProvider(container_name_for("RUN-7", "SHD-1"), devices=["0"],   # [] = CPU
                               shard_id=str(shard.id), run_id=str(run.id), runner_id=str(runner.id))
endpoint = Compute(provider).submit(JobSpec("protops-model-mock-model:latest", "score", batch))
provider.adopt()                 # endpoint if still running, else None
for line in provider.logs(follow=True): ...   # the model's stdout/stderr
provider.teardown(endpoint)      # idempotent
```

```
 host Docker ◄── /var/run/docker.sock ── runner
    └── protops-model-RUN-7-SHD-1  (--gpus device=0 · labels protops.role=model, .run, .shard, .runner)
         endpoint: http://protops-model-RUN-7-SHD-1:8000   on $PROTOPS_MODEL_NETWORK
                   http://127.0.0.1:<free port>            otherwise (runner as a plain process)
```

- Data goes over HTTP only, never host-path mounts.
- An image that isn't on the machine is pulled; a stopped container of the shard's
  name is replaced; a running one is adopted, but only if its `protops.shard` label is
  this shard's uuid. Handles restart when a DB is recreated, so a leftover
  `RUN-7-SHD-1` from an older DB is replaced, never adopted.
- It uses the Docker SDK (`docker` package), so the protops image needs no docker CLI,
  only the mounted socket.

```bash
PYTHONPATH=src pipenv run pytest tests/protops_compute/test_local_docker.py -q                     # fake Docker
PYTHONPATH=src pipenv run pytest tests/integration/test_local_docker_provider.py -q  # real Docker
```

## How the classes fit together

```mermaid
flowchart LR
    %% INPUT
    Caller["👤 job maker / orchestrator"]
    Spec["📄 JobSpec<br/>model_image · task · batch"]

    %% APPLICATION
    subgraph Compute_mod["protops_compute"]
        Compute["⚙️ Compute<br/>submit · status · poll_results · teardown"]
        Provider["🔌 ComputeProvider<br/>(Protocol)"]
        Endpoint["📍 EndpointProvider<br/>existing URL, no teardown"]
        Client["🌐 ModelClient<br/>/health · /metadata · /run · /results"]
        Error["⚠️ ComputeError"]
    end

    %% EXTERNAL
    Container["☁️ Model container<br/>(harness app)"]

    %% FLOW
    Caller -- "submit(job_spec)" --> Compute
    Spec -.-> Compute
    Compute -- "provision(image) → URL<br/>status · teardown" --> Provider
    Endpoint -. "implements" .-> Provider
    Compute -- "client for URL" --> Client
    Client -- "HTTP" --> Container
    Compute -. "health timeout,<br/>contract/task mismatch" .-> Error

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class Compute,Provider,Endpoint,Client,Error app
    class Container external
    class Caller,Spec client
```

## Quickstart

```python
from protops_compute import Compute, EndpointProvider, JobSpec
from protops_core import SequenceBatch, SequenceRecord

batch = SequenceBatch(items=[SequenceRecord(item_id="s1", sequence="MKTAYIAK")])
job_spec = JobSpec(model_image="mock-model", task="score", batch=batch)
compute = Compute(EndpointProvider("http://localhost:8001"))
job_id = compute.submit(job_spec)
# job_id == "http://localhost:8001"; that URL is what RUN.model_endpoint stores

# or in two steps, to see the model's /metadata before building the batch (the job maker bleaches
# with the model's own recipe in between):
started = compute.start("mock-model", "score")    # provision, /health, /metadata (checked)
compute.send(started.endpoint, "score", batch)     # POST /run
```

## Public API

| Name | What it does |
|---|---|
| `Compute.submit(job_spec)` | provision → wait for `/health` → check `contract_version` + `task` → `POST /run`; returns the job id (the endpoint URL). Tears the container down if any step after provisioning fails. |
| `Compute.start(image, task)` / `Compute.send(endpoint, task, batch)` | `submit` in two steps: up to the checked `/metadata` (returns `Started(endpoint, metadata)`), then `POST /run`. Each tears the container down if it fails. |
| `Compute.poll_results(job_id, since)` | one `/results` page; the caller keeps the cursor |
| `Compute.status(job_id)` / `Compute.teardown(job_id)` | as the provider knows it / best effort, never raises |
| `ComputeProvider` | the interface: `provision(image) -> endpoint`, `status`, `teardown` |
| `EndpointProvider(url)` | the `--model-endpoint` provider: an already-running container started outside protops; `provision` returns its URL regardless of image, teardown is a no-op |
| `images.expand_model_ref(ref, registry)` | what `--model` means: a short name (`mock-model`), or a name copied from `protops models list` (`protops-model-mock-model:latest`, no `/`), becomes `<registry>/protops-model-<name>:<tag>` when the API has a registry; a full reference is kept as written |
| `ModelClient(url)` | typed client for `/health`, `/metadata`, `/run`, `/results` (shared with the orchestrator) |

## `submit`

```mermaid
sequenceDiagram
    participant I as job maker
    participant C as Compute
    participant P as ComputeProvider
    participant M as Model container

    I->>C: submit(JobSpec)
    C->>P: provision(model_image)
    P-->>C: endpoint URL
    loop until healthy (or timeout)
        C->>M: GET /health
    end
    C->>M: GET /metadata
    Note over C: contract_version and task must match
    C->>M: POST /run (batch)
    M-->>C: 202
    C-->>I: job id = endpoint URL
    Note over C,P: any failure after provision → teardown, then re-raise
```

## Adding a provider (e.g. `LocalDockerProvider`)

Implement the three `ComputeProvider` methods; `Compute` and every caller
stay unchanged. `provision` returns the container's base URL once it's
reachable, and `teardown` stops it. Teardown may raise, because `Compute`
treats it as best effort.

## Tests

```bash
pipenv run pytest tests/protops_compute -q   # fake provider + the real harness app; no Docker
```
