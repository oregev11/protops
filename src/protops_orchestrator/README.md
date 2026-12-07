# protops_orchestrator: the per-shard loop

The **orchestrator** (`orchestrator.py`) is the loop a [runner](../protops_runner/README.md)
runs for each shard. It polls the model container's `/results`, writes every
page into protops-db / protops-storage, and keeps the shard's progress (rolled up into the
run) up to date until the shard ends. It is not a process of its own, and it never imports the
runner (the runner imports it, not the other way round).

Takeover and restarts (a runner that lost its shard writes nothing more) are in the
[runner README](../protops_runner/README.md); the loop only has to write each page in one
transaction that checks the shard is still its own (`RELEASED` when not).

## One loop iteration

```mermaid
flowchart LR
    %% ===== INPUT =====
    Container["🧬 Model container<br/>GET /results?since=cursor"]

    %% ===== APPLICATION =====
    subgraph Loop["Orchestrator loop"]
        Read["⚙️ 1. Re-read RUN + shard rows"]
        Poll["🌐 2. Poll /results<br/>from the shard's cursor"]
        Write["⚙️ lock shard, still ours?<br/>page_writer.write_page<br/>+ one commit:<br/>rows · progress · roll-up"]
        Fail["⚠️ 3. Poll failed<br/>count; 5 in a row = crash"]
        Report["📄 4. Re-render report<br/>runs/&lt;id&gt;/report.html"]
        Wait["⏱️ Sleep: 2s, ×1.5 up to 10s<br/>while empty or failing"]
        Finish["🏁 _finish: teardown ·<br/>final log line · status ·<br/>final report"]
    end

    %% ===== DATA =====
    subgraph Data["Data"]
        DB[("🗄️ protops-db<br/>SEQUENCE · SCORE · STRUCTURE · RUN")]
        Store[("📦 protops-storage<br/>structures · report · run log")]
    end

    %% ===== FLOW =====
    Read -->|running| Poll
    Read -->|cancelling| Finish
    Container --> Poll
    Poll -->|page| Write
    Poll -->|error| Fail
    Write --> DB
    Write -->|done| Finish
    Write --> Report
    Fail -->|below threshold| Report
    Fail -->|threshold hit| Finish
    Report --> Store
    Report --> Wait
    Wait --> Read
    Finish --> DB
    Finish --> Store

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    class Read,Poll,Write,Report,Wait app
    class Fail,Finish external
    class DB,Store data
    class Container client
```

## How a run ends

| Trigger | Final status | Also |
|---|---|---|
| a page comes back `done: true` | `succeeded` | set in that page's transaction |
| `protops run cancel` set the RUN to `cancelling` | `cancelled` | noticed at the next iteration; no OS signals, so it works across machines |
| the model's own task raised (the harness answers 500 `model run failed: …`) | `failed` at once | `error_summary = "SHD-n: model failed: <its error> (its output: protops run logs RUN-n --model)"` |
| 5 consecutive failed polls (connection error, timeout, other 5xx) | `failed` | `error_summary` |
| the orchestrator itself crashes (any other exception, at startup or mid-loop) | `failed` | `error_summary = "SHD-n: orchestrator crashed: …"`, traceback in the run log (`run_orchestrator`) |
| another runner took the shard over (this runner was asleep) | still `running` | this runner writes nothing more and returns `RELEASED` |
| the runner drains with `--now` / past its SIGTERM deadline | still `running` | handed back (claim `released`); another runner resumes it from the cursor |

Every ending goes through `_finish`: best-effort teardown, a final log line,
the status and `finished_at`, then one last report. The live report is at
`runs/RUN-<n>/report.html` (named by the run's handle), the same key on every write. It carries
`<meta http-equiv="refresh" content="5">` only while the run is live, so an
open browser tab follows the run and then stops.

## Where the logs are

| What | Where |
|---|---|
| **The run log**: everything protops logs for the run (`protops_*` loggers), incl. what bleaching did at submit (copied from `RUN.prep` when the orchestrator starts), skipped items and a crash traceback | protops-storage `runs/RUN-<n>/log.txt` = `RUN.log_uri`, re-uploaded after every poll, linked from the report, kept for **every** run |
| **The model's own output** (stdout/stderr: tracebacks, CUDA errors), for models a runner started | protops-storage `runs/RUN-<n>/SHD-<n>.model.log` = `run_shards.model_log_uri`, streamed by the runner (`protops_runner.modellog.ModelLogPump`) every 5 s and at the end, kept after the container and its machine are gone |
| **Both, merged by time** | `protops run logs RUN-n [-f] [--model \| --runner]` |
| The runner's own stdout/stderr (claims, leases, why it stopped) | wherever the runner runs: your terminal, or `docker logs` of its container |

`runlog.RunLog` is a `logging.Handler`: attach it (`with run_log.attached():`), log as usual, `publish(storage)`.

```bash
cat "$STORAGE_LOCAL_PATH/runs/RUN-7/log.txt"    # the run log (local storage); `protops run logs` shows it
```

**The transaction boundary is the key rule.** A page's rows and the new
`result_cursor` commit together. So the cursor never runs ahead of saved
data: a restart re-reads at most one page and never skips one. Asking the
container for `since=<cursor>` is also what tells it to free those items.

## What gets written per result item

| Item | Written as |
|---|---|
| `item_id` set (a **score** output) | one SCORE row per `scores` entry, with the input item's `sequence_id` **and** `structure_id` (either may be null), pointing at the item (`input_item_id`) |
| `item_id` null + `parent_id` (a **generate** output) | a new SEQUENCE stamped with that input item (`run_id` + `input_item_id`, shown as IPT-n), so its lineage is whatever the item held — a sequence, a backbone, or both |
| `item_id` null, no `parent_id` | a new SEQUENCE with `run_id` set and no `input_item_id`: the run made it, no input item did |
| `structure` present | the file goes to protops-storage, plus a STRUCTURE row linked to the output's sequence; that output's scores are recorded against it |
| `status: error`, or an id that isn't one of the run's input items | skipped and logged, but still counted in `processed_count` |

A model may return any number of outputs per input item (e.g. 8 designs per backbone).

`item_id` and `parent_id` are keys of the run's input manifest (`run_inputs.item`), not catalog
ids. The writer loads the manifest once per page and resolves each output to its item's
sequence and structure (`get_run_inputs`), stamping every row it writes with that
item. "Everything RUN-7 produced" is then each output's own indexed `run_id`.

## Tests

```bash
pipenv run pytest tests/protops_orchestrator -q     # canned /results pages, real Postgres
```
