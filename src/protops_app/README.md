# protops_app: the API process and its web UI

FastAPI app that serves the API (`/api/...`, `/api/v1/...`) and the static web UI (`static/`: the Workloads dashboard, run pages, the catalog).
The service logic lives in `protops_service`; this package only wires routes, auth and static files.

## Quickstart

```bash
scripts/up.sh && protops login --url http://localhost:8000 && protops dashboard --open
```

## What it adds for users

| Piece | What it does |
|---|---|
| every `/api` answer | carries `X-Protops-Schema`: the alembic head this API's code expects; the CLI refuses an API at another schema. The API itself refuses to start on a database at another head (one merely behind gets `PROTOPS_SCHEMA_WAIT_S`, default 60 s, to be migrated) |
| `GET /api/v1/version` | behind the API key: `{code, registry}` (the commit the API runs, its `PROTOPS_REGISTRY`); `protops whoami` and `protops login` read it |
| `static/workloads.js` run page | a toolbar with Download CSV / FASTA / JSON (`/api/v1/runs/{hid}/result?format=…`) and a Report link (`/api/v1/storage/object?uri=runs/{hid}/report.html`) |
| `static/workloads.js` Runs table | a **clear** button on each finished run and **Clear all finished** (`POST /api/v1/runs/{hid}/clear`, `POST /api/v1/runs/clear`): hides the run from this table only (`runs.cleared_at`); its data, the CLI and its run page stay. An unfinished run answers 409 |

## Tests

```bash
pipenv run pytest tests/protops_app -q   # the suite creates its own throwaway database
```
