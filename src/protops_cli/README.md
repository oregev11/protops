# protops_cli: the `protops` command line

A front end with two ways to reach the data. With `PROTOPS_API_URL` set (and `PROTOPS_API_KEY` if the API has one)
every run command asks the API (`remote.py`): `run submit` reads your files and pins the model here, then
`POST /api/v1/runs`; `status`, `wait`, `list`, `result`, `logs`, `cancel`, `runner start`, `runners list|stop`
are API calls too, and `run shell` asks where the container is, then opens it. `run prep` and `sequences|structures import` go through the API too: the CLI reads the files (and the model's recipe) here and the API does the rest. Without it the commands read and write
protops-db directly (`DATABASE_URL`, `STORAGE_*`), the way they did before the API became the only DB client. `models` talks to local Docker. docs/reference/scripts-and-cli.md is the user guide;
this page is for changing the CLI.

## Quickstart

```bash
PYTHONPATH=src pipenv run python -m protops_cli run list      # in the image: entrypoint cli run list
```

## Commands

| Command | Function | Backed by |
|---|---|---|
| `run submit --model-endpoint URL --task score [--sequences V] [--structures V] [--param k=v] [--prep step.setting=v]` | `cmd_run_submit` | `sources.resolve_*` → `protops_job_maker.submit`; prints `RUN-n  <uuid>` |
| `run status <id>` | `cmd_run_status` | `status.format_status` (timing from `protops_db.run_timing`) |
| `run result <id> [--format fasta\|csv\|json] [--out FILE]` | `cmd_run_result` | `results.run_result_records` + `format_results`: one row per (sequence, structure) pair; structure-only rows are in csv/json only |
| `run list [--status S] [--model M]` | `cmd_run_list` | `protops_db.runs.list_runs` |
| `run cancel <id>` | `cmd_run_cancel` | `set_run_status(…, "cancelling")` |
| `run prep --model-endpoint URL [--sequences V] [--structures V] [--prep step.setting=v]` | `cmd_prep` | `protops_job_maker.preview` in a rolled-back transaction, file imports into a throwaway storage: what bleaching would send, nothing kept. With an API: the CLI reads the files and the model's recipe (an image: Docker here; an endpoint: its `/metadata`), then `POST /api/v1/runs/prep` (`protops_service.prepping`) |
| `sequences import <file> [--format fasta\|genbank\|csv]` | `cmd_sequences_import` | `protops_catalog.importing`: format from the suffix (`.fasta/.fa/.faa`, `.gb/.gbk/.gp/.gpff/.genbank`, `.csv`), one reference row per record (GenBank keeps organism + features), nucleotide GenBank refused; prints `SEQ-n  N aa  organism`. With an API: the file is uploaded to `POST /api/sequences/import` |
| `structures get [STR-n …] [--run RUN-n] --out DIR [--overwrite]` | `cmd_structures_get` → `structures_get.get_structures` | needs a hub: `GET /api/v1/structures` then one file GET each; saves `DIR/STR-n.pdb\|cif`, skips files already there, names unknown ids and keeps going, exit 1 if any failed |
| `structures import <file.pdb>` | `cmd_structures_import` | `protops_catalog.store.put_structure` into the storage (with an API: the file is uploaded to `POST /api/structures/import`, which answers with the `STR-n` handle), unlinked to any sequence; prints `STR-n  <title>` and one line per chain |
| `structures export STR-n [--out FILE]` | `cmd_structures_export` | the stored structure file (e.g. a fold's PDB) to FILE or stdout; with an API: `GET /api/v1/structures/STR-n/file`. How a fold run's output leaves protops |
| `down` | `cmd_down` | stops nothing: prints how to stop protops without losing data (`docker compose stop`, `scripts/cloud/destroy.sh aws`, `protops run cancel`) and exits 1 |
| `build [MODEL]` | `cmd_build` | runs this checkout's `scripts/build_model.sh MODEL` (`protops-model-<model>:<commit>` + `:latest`); no name → lists `models/*/Dockerfile`; no API, no login |
| `up [--lab] [--gpus L] [--gpu-type T]` / `up --aws [--region R]` | `run_up` (before argparse: the flags are the script's) | runs this checkout's `scripts/up.sh`; no API, no login. `--aws` runs `scripts/cloud/apply.sh aws` instead (the cloud hub); same as `infra apply aws` |
| `seed` | `cmd_seed` | runs `docker compose run --rm --build seed` in this checkout: the demo data, idempotent |
| `infra apply\|destroy aws [--region R] [--state]` | `run_infra` (before argparse: the flags are the scripts') | runs this checkout's `scripts/cloud/apply.sh` / `destroy.sh` with the same arguments and environment |
| `login [--url U] [--key K] [--from FILE]` / `whoami` | `cmd_login` / `cmd_whoami` | `connect.check_hub` (health, then key-protected `GET /api/v1/version`); `login` saves URL, key, registry to `~/.config/protops/env` (mode 600) via `protops_config.settings_file`; `whoami` says which API, key ok, registry, the storage (`s3://bucket` or a folder, from the same call), and whether the API's commit differs from this checkout |
| `dashboard [--open]` | `cmd_dashboard` | prints the web UI's address: `$PROTOPS_API_URL`, else `http://localhost:8000`, with `?key=$PROTOPS_API_KEY` when set. No DB, no API call |
| `models list [--all]` / `models inspect <image>` | `cmd_models_*` | `models.py` (local `docker`) |

`run submit`, `runner start` and `run cancel` print `-> <API>` to stderr first when a remote API is set, so you see which hub they change.
Settings: only `bin/protops` (`launcher.py`) reads the login file, and the API you logged in to last wins over anything exported. `python -m protops_cli` (`__main__.py`; scripts, tests, the image) takes its hub from the environment only.

## How a command is built

- **A command is a plain function `(args, ctx)`.** `args` comes from argparse (`build_parser`), and
  `ctx` is a `Context` that lazily builds the DB session, storage, the `sources` resolvers and the
  job maker from env vars. Tests call the function directly with their own `Context` (fake resolvers
  and job maker, a test session), so no argparse or env setup is needed.
- **Runs are `RUN-n`.** Every `<id>` above takes `RUN-n` or a uuid (`_run_id`); output leads with
  the handle (`protops_db.handles`).
- **Errors.** `CliError` is a usage error: one line, exit 2. Expected runtime errors print one line and
  exit 1. `PROTOPS_DEBUG=1` re-raises instead, so you get the traceback.

### Adding a command
1. Write `cmd_<group>_<name>(args, ctx)`, with a one-line docstring naming its CLI form.
2. Register it in `build_parser()` with `set_defaults(func=…)`.
3. Test it through `main([...], Context(...))` in `tests/protops_cli/`.

## Tests

```bash
pipenv run pytest tests/protops_cli/test_commands.py -q        # no DB: sources, job maker + docker faked
pipenv run pytest tests/protops_cli -q                         # + status/list/cancel/result and CLI→sources→submit on Postgres
```
