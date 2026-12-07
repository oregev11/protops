# protops_dashboard: the data behind the Workloads page

The web UI's landing page (`/`) shows what the workload system is doing: which
runners are alive and where, what holds each GPU, which runs are queued with no runner serving them, and which shards
are interrupted (a laptop asleep, a crash), each with the command that fixes it. It refreshes itself every 3 s and
can't write: every read is a `READ ONLY` transaction.

This package is **only the data**. The page is `src/protops_app/static/workloads.js` (one view of the web UI, next to
Tables and the SQL console); the route is `GET /api/v1/snapshot` in `protops_service/routers/runs.py`.

## Quickstart

```bash
docker compose up -d --build postgres api && docker compose run --rm --build migrate   # the stack (or any protops API)
xdg-open http://localhost:8000/                                                        # the Workloads page (WSL: explorer.exe)
curl -s localhost:8000/api/v1/snapshot | head -c 300                                   # the same data as JSON
```

Click a run's id in the **Runs** panel for its detail (`#/runs/RUN-n`): the `protops run status` text and the run's
logs (last 200 lines per source), read-only, refreshing until the run ends. The report file and the full logs stay with
the CLI (`protops run logs`, `run result`).

With `PROTOPS_API_KEY` set on the API, open `/?key=…` once (the page and the route need the key).

The header shows the address of the API serving the page (`API 203.0.113.20:8000`), so on a lab box or the cloud hub you can tell
which one you are looking at; give that address to `protops login --url http://<it>`.

```
 Needs attention   RUN-11 waiting · queued: no runner serves it · protops runner start --run RUN-11
                   RUN-9 interrupted · RNR-3 went silent · protops runner start --run RUN-9 --shard 1
 Hosts & GPUs      HST-2 lab-1 A10G   GPU 0 RNR-4 RUN-7/SHD-7 ███░ 41%   GPU 1 free   · CPU runners: RNR-6 RUN-8
 Runners           RNR-5 RUN-7 parent alive · RNR-4 RUN-7 child alive · RNR-3 RUN-9 dead · RNR-2 stopped (done)
 Runs              unfinished, then the last 10 finished, with progress per shard
```

## Public API

| Name | What it does |
|---|---|
| `query.snapshot(session)` | everything the page shows, as JSON-able dicts; liveness on the DB clock |
| `query.read_only_snapshot(session)` | `snapshot` in a `SET TRANSACTION READ ONLY` transaction (what the route calls); needs a session that has not run anything yet |

```mermaid
flowchart LR
    %% INPUT
    Browser["👤 browser<br/>every 3 s"]

    %% APPLICATION
    subgraph API["protops API (:8000)"]
        Page["🌐 / · static/workloads.js"]
        Route["⚙️ GET /api/v1/snapshot<br/>READ ONLY txn"]
        Query["⚙️ query.snapshot"]
    end

    %% DATA
    DB[("🗄️ protops-db<br/>runs · run_shards<br/>runners · compute_hosts · leases")]

    %% FLOW
    Browser --> Page
    Browser --> Route --> Query --> DB

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Page,Route,Query app
    class DB data
    class Browser client
```

## Tests

```bash
PYTHONPATH=src pipenv run pytest tests/protops_dashboard tests/protops_app/test_ui.py -q
```

## Cloud spend

`snapshot()["spend"]` = `{month_usd, budget_usd, cloud_hosts}`: this month's estimate (host-hours × `$/h` of rented hosts,
`protops_db.workloads.month_spend_usd`, also what the API's budget guard uses), the API's `PROTOPS_MONTHLY_BUDGET_USD` when set,
and how many rented hosts are up. Each host also carries `instance_type`, `spot`, `usd_per_hour`. The Workloads page shows it as a
"Cloud spend" card (hidden until a rented host exists). It is an estimate; the AWS bill is the truth (AWS Budgets).
