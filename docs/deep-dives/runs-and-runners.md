# Deep dive: runs and runners

**[protops](../../README.md)** › **[Docs](../README.md)** › Runs and runners

### What happens in a run

1. `protops run submit` reads your input files; the API expands a short `--model` name (`mock-model`) and warns if the
   image is not in the registry yet, and resolves
   the inputs (`SEQ-n`, `STR-n`, a FASTA file, or `RUN-n` meaning "what that run produced") to catalog ids.
2. **the job maker** writes the whole job: the queued `RUN` row with its GPU, its
   input items and its **shards** (`--shards N`), and returns `RUN-n` right away. It
   starts nothing.
   A user then starts a **runner** for the run (`protops runner run --run RUN-n`); it
   claims the run's shards one after another, starts each model container next to
   itself on the GPUs it leased and runs the **orchestrator** loop for it.
3. The **orchestrator** polls the model container's `/results`, writes each page
   of sequences and scores to the DB and structures to storage, updates progress,
   and re-renders the live HTML report.
4. When the run finishes, is cancelled (`protops run cancel`) or crashes, the
   orchestrator records the final status and tears the container down.
5. `protops run status` / `run result` read it all back, through the API.

#### Launcher, runner, orchestrator: who does what

Three names, three layers, each one inside the one before it:

- **launcher**: *how* a runner gets onto a machine (`docker run` here; SSH, or SkyPilot later). It lives in the API: you ask, the API starts it.
- **runner**: *the process* that serves one run on that machine, and exits when it's done.
- **orchestrator**: *the loop* inside the runner that drives one shard from start to finish.

**1 · Forward: from your submit to the model**

```mermaid
flowchart LR
    %% INPUT
    You["You<br/>CLI or browser"]

    %% APPLICATION
    subgraph APIM["API MACHINE* · the center of everything"]
        API["API"]
        JobMaker["Job maker<br/>submit() runs here"]
        Launcher["Launcher"]
    end

    DB[("protops-db<br/>stores the runs")]

    subgraph GPUM["GPU MACHINE* · laptop, lab box or cloud VM"]
        subgraph RC["runner container"]
            Runner["Runner"]
            Orch["Orchestrator"]
        end
        Model["model container<br/>on the GPU"]
    end

    %% FLOW
    You == "1 · submit, start" ==> API
    API == "submit" ==> JobMaker
    JobMaker == "writes the queued run" ==> DB
    API ==> Launcher
    Launcher == "2 · starts" ==> Runner
    Runner == "3 · starts" ==> Model
    Runner == "4 · hands over a shard" ==> Orch

    linkStyle 0,1,2,3,4,5,6 stroke:#10b981,stroke-width:4px,color:#065f46

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,JobMaker,Launcher,Runner,Orch app
    class DB data
    class Model external
    class You client
```

**2 · Backward: results from the model to the DB**

```mermaid
flowchart RL
    %% APPLICATION
    subgraph APIM["API MACHINE* · the center of everything"]
        API["API"]
        Launcher["Launcher"]
    end

    subgraph GPUM["GPU MACHINE* · laptop, lab box or cloud VM"]
        subgraph RC["runner container"]
            Runner["Runner"]
            Orch["Orchestrator"]
        end
        Model["model container<br/>on the GPU"]
    end

    %% DATA
    DB[("DB + storage")]

    %% FLOW
    Model == "1 · results" ==> Orch
    Orch == "2 · pages" ==> API
    API == "3 · stored" ==> DB

    linkStyle 0,1,2 stroke:#10b981,stroke-width:4px,color:#065f46

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,Launcher,Runner,Orch app
    class DB data
    class Model external
```

*Machine* = a computer (laptop, lab box, cloud VM). *Container* = an isolated program Docker starts on a machine.
\* The API machine and the laptop / lab box (the GPU machine) can be the same machine. The runner never touches the DB:
it only talks to the API (claims, heartbeats, results).
The orchestrator is not a container, just a loop inside the runner's.

| | Launcher | Runner | Orchestrator |
|---|---|---|---|
| Answers | *Where* does the runner run, and how does it get there? | *Which* shards of this run, on which GPUs, and is it still alive? | *How* do this shard's results get into the DB? |
| What it is | A small plug-in (the `Launcher` Protocol), picked by the API's `PROTOPS_LAUNCHER` | A process: `protops runner run` (the image's `runner` role) | A loop inside the runner, not a process |
| Scope | One start | One run: all its shards, K at once with `--n-parallel K` | One shard |
| Lives for | Seconds: it starts the runner and returns | Until the run has no shard left, or it's stopped / its lid closes | As long as that shard's model is working |
| Runs on | The API's machine (`POST /runs/{id}/start`) | The machine with the GPUs, always | Inside the runner |
| Talks to | Docker (later SSH, SkyPilot); lives in the API | The API, with its run token (claims, heartbeats, GPU leases); Docker (it starts the models) | The model's `/results`; the API (pages, files) |
| Writes | Nothing in the DB (the runner registers itself) | through the API: `compute_hosts`, `runners`, `compute_leases`, `runner_claims` | Sequences, scores, structures; shard progress and cursor |
| If it dies | Nothing is lost: start it again | Its shard is *interrupted*: another runner resumes it from the cursor | It can't die alone; if the model dies, the shard fails |
| Swappable | Yes: `local`, `ssh`, `skypilot` (on hold); an API setting | No: the same everywhere | No |

- **A launcher is optional.** `protops runner run --run RUN-7` in a terminal on the GPU
  machine is a runner with no launcher. `protops runner start` is "a launcher starts that
  same command for you", in a container or (later) on another machine.
- **`--n-parallel K`** turns the runner into a *parent* that spawns K *child* runners on the
  same machine (on SkyPilot: K nodes). Each child holds its own GPU and runs its own
  orchestrator loop, one shard at a time.
- **The job maker is not a fourth process.** Its `submit()` runs **inside the API, on the API machine**, when `protops run submit`
  posts a run, and the runner calls its `start_job()` once per shard on the GPU machine. The next section has the detail.

#### Inside one shard: job maker vs orchestrator

The **job maker** (`protops_job_maker`) makes the job and starts its shards. The
**orchestrator** (`protops_orchestrator`) then drives it until it's finished. One works
at the start, the other for the rest of the run.

```mermaid
flowchart LR
    %% INPUT
    Submit["⌨protops run submit"]
    Runner["runner<br/>claims a shard"]

    %% APPLICATION
    subgraph Init["JOB MAKER · protops_job_maker · seconds · submit() runs inside the API, ON THE API MACHINE; start_job() runs in the runner, on the GPU machine"]
        Sub["submit()<br/>validate task / shape / gpu / --prep names → pin the model<br/>write RUN + run_inputs + SHD-0..N-1 → commit<br/>starts NOTHING"]
        Job["start_job(shard)<br/>start the pinned model → /health → /metadata<br/>bleach the shard's items with its recipe<br/>POST /run → shard running"]
    end

    subgraph Orch["ORCHESTRATOR · protops_orchestrator · minutes to hours"]
        Loop["loop until done: GET /results?cursor=…<br/>write each page to DB / storage EXACTLY ONCE<br/>advance result_cursor · progress · live report · run log<br/>watch for cancelling · detect a dead model"]
        End["end: shard succeeded / failed / cancelled<br/>roll up the run · tear the container down"]
    end

    %% EXTERNAL
    Model["model container"]

    %% DATA
    DB[("DB + storage")]

    %% FLOW
    Submit --> Sub
    Sub -- "queued run + shards" --> DB
    Runner --> Job
    Job -- "starts" --> Model
    Job -- "endpoint of a working model" --> Loop
    Loop -- "GET /results" --> Model
    Loop -- "pages, cursor" --> DB
    Loop --> End

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Sub,Job,Loop,End,Runner app
    class DB data
    class Model external
    class Submit client
```

| | Job maker | Orchestrator |
|---|---|---|
| Job | Write the job (`submit`) and start a shard (`start_job`) | Pull a running shard's results and write them |
| Runs for | Seconds, then returns | As long as the model is working |
| Talks to the model | `/health`, `/metadata`, `POST /run` | `/results` (paging by cursor), until it's done |
| Writes | The `runs`, `run_inputs` and `run_shards` rows | Sequences, scores, structures; progress; cursor; report; log |
| Handles failure | Provisioning or `/run` fails → shard `failed` | Model dies or is cancelled mid-run; resumes from the cursor |

**Who calls them.** Only two *processes* exist: `protops run submit` and the **runner**.
The job maker and the orchestrator are *code* that those processes call. Neither one is a
process of its own:

| Name | What it is | Called by | When |
|---|---|---|---|
| **job maker** (`protops_job_maker`, formerly "run initiator") | a library: `submit()` + `start_job()` | `submit()`: the API, **on the API machine**, when `protops run submit` posts a run (only a direct-database development setup runs it inside the CLI). `start_job()`: the runner, on the GPU machine | once per run, then once per shard |
| **runner** (`protops runner run --run RUN-n`) | **the process** that serves one run, on the GPU machine | you, or a launcher | until the run has no shard left |
| **orchestrator** (`protops_orchestrator`) | a loop: drive one running shard to the end | the runner, after `start_job()` | once per shard |

```mermaid
flowchart LR
    %% INPUT
    You["you"]

    %% APPLICATION
    subgraph P1["process 1 · the API, ON THE API MACHINE (POST /runs from protops run submit) · seconds"]
        Submit["job maker · submit()<br/>write RUN + SHD-0..N-1<br/>starts nothing"]
    end

    subgraph P2["process 2 · runner · protops runner run --run RUN-n · on the GPU machine"]
        Claim["runner<br/>claim the next shard"]
        Start["job maker · start_job(SHD-i)<br/>start the model container<br/>on the leased GPUs"]
        Loop["orchestrator · loop(SHD-i)<br/>pull results until the shard ends"]
    end

    %% DATA
    DB[("DB + storage")]

    %% EXTERNAL
    Model["model container<br/>(sibling of the runner)"]

    %% FLOW
    You --> Submit
    Submit -- "queued run + shards" --> DB
    DB -- "queued shard" --> Claim
    Claim --> Start
    Start -- "starts" --> Model
    Start --> Loop
    Loop -- "GET /results" --> Model
    Loop -- "rows, files, cursor" --> DB
    Loop -- "shard done → next" --> Claim

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Submit,Claim,Start,Loop app
    class DB data
    class Model external
    class You client
```

The runner calls `start_job` and the orchestrator loop one after the other, inside its own
process. In the local setup, `start_job` starts the container with `LocalDockerProvider`.
When the loop finishes a shard, the runner claims the next one. It exits when none are left.

