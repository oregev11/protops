 # Project layout

**[protops](../README.md)** › **[Docs](README.md)** › Project layout

## Project layout

```
protops/
  src/
    protops_db/               # Postgres models, run operations, SEQ-/STR-/RUN- handles (SQLAlchemy + Alembic, see its README)
    protops_core/             # in-memory SequenceRecord/SequenceBatch
    protops_config/           # credentials & config, env-var-only
    protops_storage/          # put/get/delete/url_for: local path or S3
    protops_prep/             # bleaching: cleaning steps + recipes, run on each input for its model (see its README)
    protops_app/              # serve/migrate/seed roles: the protops image
    protops_catalog/          # catalog HTTP API, web UI, import sources and file formats
    protops_model_harness/    # layer 1 of every model image: the 4-endpoint contract
    protops_compute/          # where model containers run + typed client for them (see its README)
    protops_job_maker/    # sources.py (input value → catalog ids) + submit() (queue a run) + start_job() (see its README)
    protops_runner/           # runner.py (serve one run, lease GPUs) + parallel.py (--n-parallel children) (see its README)
    protops_orchestrator/     # the per-shard loop: poll /results, write each page once, report, run log (see its README)
    protops_launchers/        # what starts a runner for a run: the `local` launcher, run shell (see its README)
    protops_dashboard/        # the Workloads page's data: `snapshot` (see its README); the page itself is protops_app/static/workloads.js
    protops_cli/              # `protops` CLI: run, models, sequences/structures import (see its README)
  models/                     # one folder per model image: adapter.py, main.py, Dockerfile
  scripts/                    # build_model.sh, smoke_model.sh, new_model.py
  docs/                       # guides, deep dives, reference
  tests/                      # tests mirror src/ 1:1
  alembic/                    # migrations
  Dockerfile, docker-compose.yml  # one image, multiple roles
  plans/                      # per-ticket implementation plans (local only, git-ignored)
```

