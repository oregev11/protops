# protops_db: the database of record

Postgres persistence for protops: the SQLAlchemy models, the
Alembic migrations, and small helpers over a caller-owned `Session`. Every other
module reads and writes the DB through here; nothing above it imports SQLAlchemy
directly. The helpers never commit, so a caller can group several writes into one
transaction (the orchestrator writes a page of rows and its progress together).

## Quickstart

```bash
# the RUN-7 row, by its readable id
DATABASE_URL=postgresql+psycopg2://postgres:postgres@localhost:5544/protops PYTHONPATH=src pipenv run python -c "
from protops_db.database import make_engine, make_session_factory
from protops_db.handles import get_by_handle
with make_session_factory(make_engine())() as s: print(get_by_handle(s, 'RUN-7').status)"
```

## Public API

| Module | What it gives you |
|---|---|
| `models` | ORM rows: `SequenceRow`, `Structure`, `Run`, `Score`, `RunInput`, `RunInputPart`; workloads: `RunShard`, `ComputeHost`, `ComputeLease`, `Runner`, `RunnerClaim` ([DB tables](../../docs/db-tables.md#db-tables)) |
| `runs` | the RUN lifecycle: `create_run`, `get_run`, `list_runs`, `set_run_endpoint`, `update_run_progress`, `set_run_status`; a run's input manifest: `InputItem`, `add_run_inputs`, `get_run_inputs`, `get_input_item` (`run_inputs` / `run_input_parts`, IPT-n) |
| `workloads` | shards, hosts, GPU leases and runners: `create_shard`, `set_shard_status`, `roll_up_run`; `register_host`, `free_gpus`, `lease_gpus`, `release_leases`; `register_runner`, `heartbeat`, `set_runner_status`, `runner_state`, `live_runners`, `lost_claim`, `list_runners`, `runner_shards`, `stop_runner`, `db_now`; `claimable_count`, `claim_next_shard` (`FOR UPDATE SKIP LOCKED` over the `claimable_shards` view), `finish_claim`, `release_shard` |
| `handles` | readable ids (`SEQ-142`, `STR-31`, `RUN-7`, `SHD-9`, `RNR-3`, `HST-2`): `get_by_handle`, `parse_handle`, `format_handle`, `reserve_handle` |
| `run_timing` | `elapsed_seconds`, `eta_seconds`, `format_duration` for `run status` |
| `database` | `make_engine`, `make_session_factory` (read `DATABASE_URL`) |
| `migrations` | `alembic_config`, `upgrade_head` (the `migrate` role) |
| `schema_doc` | regenerates `docs/db-tables.md` from `models` |

```mermaid
flowchart LR
    %% INPUT
    Callers["⚙️ catalog · job maker · orchestrator · CLI"]

    %% APPLICATION
    subgraph DB["protops_db"]
        Helpers["runs · workloads · handles · run_timing"]
        Models["models (ORM)"]
    end

    %% DATA
    Postgres[("🗄️ Postgres")]
    Alembic["alembic/versions"]

    %% FLOW
    Callers --> Helpers --> Models --> Postgres
    Callers -->|rows added directly| Models
    Alembic -->|migrate role| Postgres

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class Helpers,Models,Alembic app
    class Postgres data
    class Callers client
```

## Workloads in one example

```python
host = register_host(s, name="lab-1", devices=["0", "1"], gpu_type="A10G")   # HST-1, two GPUs
runner = register_runner(s, host_id=host.id, run_id=run.id, started_by="alice")  # serves RUN-7 only
leases = lease_gpus(s, host.id, runner.id, n=1)   # [GPU 0], or None while the GPUs are held; [] for CPU
shard = claim_next_shard(s, runner.id, lease_ids=[l.id for l in leases])   # SKIP LOCKED: never two owners
set_shard_status(s, shard.id, "succeeded"); roll_up_run(s, shard.run_id)   # RUN = sum of shards
finish_claim(s, runner.id, shard.id); release_leases(s, leases); s.commit()
```

A runner silent for `RUNNER_ALIVE_S` (30 s) is dead: its leases expire on the
next `lease_gpus` and its shard shows up in `claimable_shards` again, so another
runner started for the run takes over from the shard's cursor. A runner that
wakes up to find itself silent that long (`lost_claim`) exits instead of continuing.

## Changing the schema

1. Edit `models.py`, then add a migration in `alembic/versions/` (literal values,
   never imports from `protops_db`: a migration describes its own revision).
2. Regenerate the README tables: `PYTHONPATH=src pipenv run python -m protops_db.schema_doc`.
3. Add an upgrade/downgrade test to `tests/protops_db/test_migrations.py`.

## Tests

```bash
# needs a throwaway Postgres; the session ends with `alembic downgrade base`, so never the compose DB
docker run -d --rm --name protops-test-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5599:5432 postgres:16
pipenv run pytest -q tests/protops_db   # creates its own protops_test_* database on that cluster
```
