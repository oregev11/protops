# Development

**[protops](../README.md)** › **[Docs](README.md)** › Development

### Where protops lives and who signs it

- **Repository:** [github.com/oregev11/protops](https://github.com/oregev11/protops), under the maintainer's personal account (an
  organisation named `protops` is not possible: that GitHub name is taken by an unrelated account). Moving it to an organisation later
  keeps the repository's redirects but **not** the image name, so decide before the first image is public.
- **Image (optional):** everyone can build the platform image from the Dockerfile (`protops up`). The repository's release workflow can also
  publish `ghcr.io/oregev11/protops:X.Y.Z` (and `latest`) when a `vX.Y.Z` tag is pushed, but only where the repository variable
  `PUBLISH_IMAGE` is `true`. A new GHCR package is private; it is set to public once, after the first build, so `docker pull` works without logging in.
- **Commit identity:** every public commit is authored and committed by one GitHub *noreply* identity (`<id>+<login>@users.noreply.github.com`),
  never a personal address. The release script pins it and refuses to push if the commit carries anything else, even when a personal
  address is set in your shell or git config.
- **Names:** `protops` is free on PyPI and Docker Hub and is not used there: the only registry we publish to is GHCR.

### Setup

```bash
# pin & install the Python version this project uses
pyenv install -s 3.11.7
# use that Python version in this folder
pyenv local 3.11.7

# install dependencies (runtime + dev) into a project-local .venv
pipenv install --dev

# install the local pre-commit hook (fast unit suite, runs on every commit)
pipenv run pre-commit install
```

### Configuration

All config is read directly from environment variables. `protops_config` has
no config file, no CLI flags, and no silent defaults: `require_env` raises a
clear `MissingConfigError` the instant a required var isn't set, rather than
quietly falling back to something that happens to work on one machine. The
var names below are *exactly* what you set on a container; there's no
translation layer between the code and however it's deployed.

| Var | Example | Required for |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg2://postgres:postgres@localhost:5433/protops` | **the API**, migrations, `DatabaseConfig.from_env()`. Never on a runner or a laptop that uses the API. The **tests** do not need it — they create their own database and ignore the one this names ([Testing](#testing)) |
| `CONSOLE_DATABASE_URL` | `postgresql+psycopg2://protops_console:<pw>@localhost:5433/protops` | optional: the SQL console's own least-privilege login. `migrate` sets that role's password from it; unset → the console uses `DATABASE_URL`'s login and logs a warning |
| `PROTOPS_MODEL_NETWORK` | `protops_default` | optional: the Docker network a runner shares with the model containers it starts (`LocalDockerProvider`); unset → models publish a free port on 127.0.0.1 |
| `PROTOPS_API_URL` | `http://lab-1:8000` | the CLI: the API it talks to. A runner: the API it works for (set by the launcher) |
| `PROTOPS_API_KEY` | `…` | the CLI: the shared key, when the API has one. The API: turns the key on for everyone |
| `PROTOPS_API_TOKEN` | `prt1.…` | a runner only: its run token (the launcher passes it; `protops run token RUN-n` makes one) |
| `PROTOPS_TOKEN_SECRET` | `$(openssl rand -hex 32)` | the API: signs run tokens (`PROTOPS_RUN_TOKEN_TTL_S`, default 72 h). Unset: no run tokens |
| `PROTOPS_LAUNCHER`, `PROTOPS_RUNNER_API_URL`, `PROTOPS_SSH_TARGET`, `PROTOPS_IMAGE`, `RUNNER_GPUS`, `RUNNER_GPU_TYPE`, `RUNNER_HOST` | `local`, `http://host.docker.internal:8000` | the API: how it starts runners (`POST /api/v1/runs/{id}/start`) and what the runners' machine has |
| `PROTOPS_RESTART_AMNESTY_S`, `PROTOPS_MAX_BODY_MB` | `600`, `64` | the API: grace window for heartbeats after a restart; largest request body |
| `PROTOPS_USER` | `alice` | optional: who submits runs / starts runners (`submitted_by`); default: the OS user |
| `STORAGE_TARGET` | `local` or `s3` | `protops-storage`; picks which of the two rows below apply |
| `STORAGE_LOCAL_PATH` | `/data/protops-storage` | `protops-storage`, required when `STORAGE_TARGET=local` |
| `STORAGE_S3_BUCKET` | `protops-storage-prod` | `protops-storage`, required when `STORAGE_TARGET=s3` |
| `STORAGE_S3_REGION` | `us-east-1` | `protops-storage`, optional S3 override |

AWS credentials aren't a protops var: `boto3` reads the standard
`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/`AWS_DEFAULT_REGION` (or an
instance/role profile) on its own, so `StorageConfig.from_env()`
deliberately never touches them, and nothing secret is duplicated into
protops' own config layer.

Passing these vars to a container (`-e`, `--env-file`, Compose): see
[Configuring a container](#configuring-a-container).

### Testing

pytest only. Tests mirror `src/` one to one under `tests/`. Integration tests
need a Postgres; the rest don't.

**The suite creates its own database and never opens one you hand it.** Each session
creates `protops_test_<timestamp>_<id>`, migrates it, runs in it and drops it at the end. That
matters because the suite is destructive by design — `tests/protops_db/test_migrations.py` runs
`alembic downgrade base` as the first act of each of its tests — so it must never be aimed at a
database holding anything. A `DATABASE_URL` is read for its **host, port, user and password only**;
the database it names is ignored, so even pointing it at the compose DB
(`localhost:5544/protops`) cannot harm it.

Where the cluster comes from, first match wins:

| Variable | Effect |
|---|---|
| `PROTOPS_TEST_POSTGRES_URL` | the cluster to create the test database on |
| `DATABASE_URL` | its host/port/user/password only — **its database name is ignored** |
| *(nothing set)* | the throwaway on `localhost:5599` below |
| `PROTOPS_TEST_DATABASE_URL` | escape hatch for a cluster that forbids `CREATE DATABASE`: used exactly as given, and **that database will be wiped** |

```bash
# a throwaway Postgres for the tests; no database to create, the suite makes its own
docker run -d --rm --name protops-test-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5599:5432 postgres:16
```

Every command below needs no `DATABASE_URL`: with the throwaway above running, the suite finds it.
Add `PROTOPS_TEST_POSTGRES_URL=…` to use a different cluster.

| What | Command |
|---|---|
| Fast unit suite (no DB at all; what the pre-commit hook runs) | `pipenv run pytest -m "not integration"` |
| Full suite (unit + integration; what CI runs, ≈ 10 min) | `pipenv run pytest` |
| Workload scenarios, end to end: closing the lid, another runner taking over, parallel shards, cancel, and runners on a stand-in lab box over ssh (needs Docker; builds `protops:latest`, ≈ 6 min) | `pipenv run pytest tests/integration/workloads -v` |
| End-to-end run pipeline: a score run, a cancelled generate run, one run per input shape (needs Docker: starts the compose mock model on :8101) | `pipenv run pytest tests/integration -q` |
| Real ESM-IF generate → score on CPU (~1 min; opt-in, needs `protops build esm_if`, which builds the torch base first if it is missing) | `PROTOPS_REAL_MODELS=1 pipenv run pytest tests/integration/test_real_esm_if.py -q` |
| Catalog API end to end (round-trips for every format, browse/query, guardrails) | `pipenv run pytest tests/protops_catalog/test_api.py` |
| Model harness (no DB, no Docker) | `pipenv run pytest tests/protops_model_harness -q` |
| Proof the suite cannot touch a database it was handed | `pipenv run pytest tests/test_provisioning.py -q` |

Every run prints which cluster it will use as a header line, so a surprise is visible before the
tests start:

```
protops: database tests create a fresh protops_test_* database on
         postgresql+psycopg2://postgres:***@localhost:5599/postgres (from the default throwaway cluster)
```

A test that needs the database is marked `integration` **automatically**, derived from the fixtures
it requests (`db_engine`, `db_session`, `_test_database`) rather than from a marker someone has to
remember — see `tests/conftest.py`. So `-m "not integration"` is guaranteed to need no Postgres, and
a database test can no longer end up in the fast suite and skip there silently.
| Model adapters (no Docker) | `pipenv run pytest tests/models -q` |


Tear the throwaway DB down when you're done: `docker rm -f protops-pg`.

**CI.** `.github/workflows/tests.yml` runs the full suite against a
`postgres:16` service container on every push/PR to `main`; it's the actual
merge gate. The local pre-commit hook (`.pre-commit-config.yaml`) only runs
the fast, DB-free subset, so it stays quick on every commit.

#### What CI runs

| Event | Runs |
|---|---|
| PR into `dev`, `main` or an `epic/*` branch; push to `main` | the **full** suite (unit + integration, Postgres service), the Terraform check, and the public-tree check |
| PR into any other branch (the parent of a stacked PR) | the **fast** suite only (`pytest -m "not integration"`, about 20 s, no services) |

A newer push to the same PR branch cancels the run still going for the older one, and dependencies are cached (`cache: pipenv`), so
a private repo on the Free plan (2,000 minutes a month) is not drained by a busy week. `tests/test_ci_cost.py` pins these rules.
GitHub's Free plan cannot require a passing check before merging: the full suite is a convention you follow, not a protection.

#### Scanning the tree before a release

The release is a `git archive` of a tag, so scan exactly that, not your working directory (which may hold untracked files):

```bash
mkdir /tmp/export && git archive <tag-or-HEAD> | tar -x -C /tmp/export
gitleaks detect --no-git --source /tmp/export --redact --no-banner --exit-code 2    # 0 clean, 2 secrets found, 1 could not scan
find /tmp/export -type f -size +5M                                                 # nothing may be this large
```

A snap-installed `gitleaks` cannot read `/tmp`: use a folder in your home. `.gitleaks.toml` allow-lists the one placeholder value a
test asserts; keep that list narrow. Datasets and structures need a row in [docs/data-licences.md](data-licences.md)
(`tests/test_data_licences.py` checks it).

### Docker

protops ships as **one Docker image with multiple roles**. The
same image is the API server, the migration job, the demo-data seeder, the
`protops` CLI and each run's runner; a single argument at `docker run`
time picks which. Docker Compose wires that image to a Postgres container for
local development.

```mermaid
flowchart LR
    %% INPUT
    Src[("src/ + alembic/<br/>Pipfile.lock")]

    %% APPLICATION
    subgraph Image["protops image (Dockerfile)"]
        Entry["entrypoint.py<br/>dispatch on 1st arg"]
        Serve["serve<br/>FastAPI on :8000"]
        Migrate["migrate<br/>alembic upgrade head"]
        Seed["seed<br/>demo data, idempotent"]
        Cli["⌨cli<br/>protops …"]
        Orch["runner<br/>one per run"]
    end

    %% DATA
    DB[("protops-db<br/>Postgres")]

    %% FLOW
    Src -- "docker build" --> Entry
    Entry --> Serve
    Entry --> Migrate
    Entry --> Seed
    Entry --> Cli
    Entry --> Orch
    Serve --> DB
    Migrate --> DB
    Seed --> DB
    Cli --> DB
    Orch --> DB

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    class Entry,Serve,Migrate,Seed,Cli,Orch app
    class Src,DB data
```

#### Which tool for which case

| Case | Use | Why |
|---|---|---|
| Writing code, running tests, debugging | **pipenv** (no Docker for the app) + a throwaway Postgres container ([Testing](#testing)) | Fastest loop: no image rebuild on every change |
| Trying the whole stack locally, demoing, checking the image works | **Docker Compose** | One command brings up DB + API, wired and health-checked |
| Running a single role against a DB that already exists (remote/cloud Postgres, a CI job, a one-off migration) | **plain `docker run`** | No Compose needed, just the image + env vars |
| Deploying | the **image** (built once, configured by env vars) | Same image everywhere; only env vars change |

#### Common workflows

```bash
# first run: build image, start DB + API, create schema, add demo data
docker compose up -d --build
# create the database tables
docker compose run --rm --build migrate
# load the demo data (same as `protops seed`)
docker compose run --rm --build seed
curl localhost:8000/api/health            # {"status": "ok"}

# status and logs
docker compose ps
# follow the API's log
docker compose logs -f api

# after changing code or Pipfile: rebuild (plain `up` reuses the old image)
docker compose up -d --build
# `migrate` and `seed` have their own images that `up --build` doesn't rebuild,
# so always run them with --build; a stale migrate stops at an old schema revision.

# after adding a migration
docker compose run --rm --build migrate

# SQL shell into the compose DB
docker compose exec postgres psql -U postgres -d protops
# or from your machine
psql postgresql://postgres:postgres@localhost:5544/protops

# shell inside the app image (bypasses the entrypoint)
docker compose run --rm --entrypoint bash api
```

#### Shutting everything down

`protops down` does not stop anything, on purpose: a stop that also removes the database or the cloud hub is too easy to type by mistake. It prints the lines below and the cloud one (`scripts/cloud/destroy.sh aws`, setup C.6) and exits 1.

```bash
docker compose --profile models --profile dev down                              # stop + remove every container; DB data kept
docker compose --profile models --profile dev down -v && rm -rf ./data/storage  # …and wipe the DB volume and stored files
docker compose --profile models --profile dev stop                              # or just pause; resume with `docker compose --profile models start`
```

- **Why the profiles:** the mock model is in the `models` profile and
  `migrate`/`seed` in `dev`. A plain `docker compose down` skips them, leaves
  them running, and warns "Network protops_default: resource is still in use".
- **Not compose's:** containers started with `docker run` (e.g.
  `scripts/smoke_model.sh`, or a `protops-esm-if` you started by hand) aren't
  stopped by `down`. Check `docker ps` and remove them with `docker rm -f <name>`.

#### The image (`Dockerfile`)

| Step | What it does | Why |
|---|---|---|
| `FROM python:3.11.7-slim` | Minimal Debian + the exact Python version pinned for the repo | Small image, same interpreter as local dev |
| `RUN pip install pipenv` → `COPY Pipfile Pipfile.lock` → `pipenv install --system --deploy` | Installs **runtime** deps (`[packages]`, not `[dev-packages]`) straight into the image's Python | `--deploy` fails the build if the lock is stale; `--system` skips a pointless virtualenv inside the container |
| `COPY src/ alembic/ alembic.ini pyproject.toml` | Adds only what runs in production | Deps are installed *before* code is copied, so a code-only change reuses the cached dependency layer and rebuilds in seconds |
| `ENV PYTHONPATH=/app/src` | Makes `import protops_*` resolve to `/app/src` | The project isn't pip-installed (src layout), so Python needs to be told where the packages are |
| `ENTRYPOINT [... "protops_app.entrypoint"]` + `CMD ["serve"]` | Fixed program + default argument | `docker run protops` → `serve`; `docker run protops migrate` → `migrate` |

`.dockerignore` keeps `tests/`, `plans/`, `.venv`, `.git`
and **`.env` files** out of the build context, so no secrets or dev-only
files end up in the image. Nothing location-specific or secret is baked
in; every setting arrives at runtime as an env var.

**Roles** (`src/protops_app/entrypoint.py`):

| Role | Runs | Lifetime | Needs |
|---|---|---|---|
| `serve` (default) | `uvicorn protops_app.api:app` on `0.0.0.0:8000` | long-running | `DATABASE_URL`, optional `CONSOLE_DATABASE_URL` |
| `migrate` | `alembic upgrade head` (`protops_db.migrations.upgrade_head`), then the console login from `CONSOLE_DATABASE_URL` if set | runs once, exits | `DATABASE_URL`, optional `CONSOLE_DATABASE_URL` |
| `cli` | the `protops` command line (`protops_cli.main`) | one command, exits | `DATABASE_URL`, `STORAGE_*` |
| `runner` | `protops runner run --run RUN-n [--shard I] [--gpu G --force]`: serves one run (its shards' models as sibling containers, Docker socket mounted) | until the run has nothing left | `PROTOPS_API_URL`, `PROTOPS_API_TOKEN`, `/var/run/docker.sock` (no DB, no storage) |
| `seed` | demo data in every table: crambin (1CRN) structure file paired with its one chain's sequence, an ESM2 `generate` run with 4 derived variants (one chained), an ESM2 `score` run with `esm_pll` scores; re-running is a no-op | runs once, exits | `DATABASE_URL`, `STORAGE_*`, migrated schema |

A new *model* gets its own separate image,
never a change to this one.

**Build and run the image on its own:**

```bash
# build once, tag it "protops"; GIT_SHA is the commit recorded on every run it submits (runs.git_sha)
docker build --build-arg GIT_SHA=$(git rev-parse HEAD) -t protops .

# run a role against any reachable Postgres
docker run --rm -e DATABASE_URL="postgresql+psycopg2://user:pass@db-host:5432/protops" protops migrate
# start the API against your own Postgres
docker run --rm -p 8000:8000 -e DATABASE_URL="postgresql+psycopg2://user:pass@db-host:5432/protops" protops serve
```

> [!NOTE]
> From inside a container, `localhost` is the container itself, not your
> machine. To reach a Postgres running on your host, use
> `host.docker.internal` as the DB host (Docker Desktop / WSL).

#### Docker Compose (`docker-compose.yml`)

Compose runs the image and Postgres together on a private network for
**local development only**: the password and URLs in it are dev
defaults, not deployment config.

```mermaid
flowchart LR
    %% INPUT
    Dev["Developer<br/>localhost"]

    %% APPLICATION
    subgraph Net["compose network"]
        API["api<br/>role serve"]
        Migrate["migrate<br/>profile dev, one-off"]
        Seed["seed<br/>profile dev, one-off"]
        PG[("postgres:16<br/>postgres:5432")]
    end

    %% FLOW
    Dev -- ":8000" --> API
    Dev -- ":5544" --> PG
    Dev -. "compose run" .-> Migrate
    Dev -. "compose run" .-> Seed
    API -- "starts once healthy" --> PG
    Migrate --> PG
    Seed --> PG

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,Migrate,Seed app
    class PG data
    class Dev client
```

| Service | Image | Role | Starts on `up`? | Host port |
|---|---|---|---|---|
| `postgres` | `postgres:16` | protops-db | yes | `5544` → 5432 |
| `api` | built from `Dockerfile` | `serve`: the front door for CLI, runners and browser; starts runners through the Docker socket | yes | `8000` → 8000 |
| `migrate` | built from `Dockerfile` | `migrate` | no (`dev` profile) | — |
| `seed` | built from `Dockerfile` | `seed` | no (`dev` profile) | — |
| `runner` | the same image | `runner` for one run, with a run token and the API's address only | no (`runner` profile; `docker compose --profile runner run --rm runner --run RUN-7`) | — |
| `mock-model` | built from `models/mock_model/Dockerfile` | mock model (score + generate) | no (`models` profile) | `8101` → 8000 |

How the pieces fit:

- **Service names are hostnames.** Inside the network, containers reach
  Postgres at `postgres:5432`; that's what their `DATABASE_URL` uses.
  From **your machine**, the same DB is at `localhost:5544` (5544 avoids
  clashing with a Postgres you may already run on 5432, or the 5433
  throwaway from [Testing](#testing)).
- **Health-gated startup.** `postgres` has a `pg_isready` healthcheck;
  every other service has `depends_on: condition: service_healthy`, so
  nothing tries to connect before Postgres accepts connections.
- **Profiles.** `migrate` and `seed` (`dev`) are one-off jobs, and the
  mock model (`models`) is opt-in, so a plain `docker compose up` starts
  none of them. `docker compose run <service>` starts a one-off job
  (no `--profile` needed); the mock needs `docker compose --profile models
  up -d mock-model`, and `down` needs `--profile models` too,
  or it leaves them running.
- **`command:` overrides `CMD`.** Each service sets its role, e.g.
  `command: ["migrate"]` → `python -m protops_app.entrypoint migrate`.

#### Configuring a container

Since config is env-var-only ([Configuration](#configuration)), running
the image in any role needs nothing beyond setting the same vars on the
container: no baked-in values, no per-environment image variant.
Compose sets them inline under `environment:`; with plain `docker run`:

```bash
# start the API with a database and an S3 bucket; credentials as environment variables
docker run --rm \
  -e DATABASE_URL="postgresql+psycopg2://user:pass@db-host:5432/protops" \
  -e STORAGE_TARGET=s3 \
  -e STORAGE_S3_BUCKET=protops-storage-prod \
  -e AWS_ACCESS_KEY_ID=... \
  -e AWS_SECRET_ACCESS_KEY=... \
  protops serve
```

Or collect them once in a `.env` file (`.gitignore`d and
`.dockerignore`d; never commit one) and hand the whole file over:

```bash
# .env
DATABASE_URL=postgresql+psycopg2://postgres:postgres@postgres:5432/protops
STORAGE_TARGET=local
STORAGE_LOCAL_PATH=/data/protops-storage
```

```bash
# start the API with all its settings read from that file
docker run --rm --env-file .env protops serve
```

Swapping `STORAGE_TARGET=local` for `STORAGE_TARGET=s3` (plus the
`AWS_*`/`STORAGE_S3_*` vars) is the entire local → cloud storage
switch: no image rebuild, no code change (run
location, `protops-db`, and `protops-storage` are each independently
switchable between local/remote/cloud).

**One storage, shared with the CLI.** `api` and `seed` bind-mount
`./data/storage` and run as your user (`user: "${UID:-1000}:${GID:-1000}"`), so
a structure uploaded in the UI is a file your CLI runs can read, and vice versa.

> [!NOTE]
> Two things to know:
>
> - **Create the folder first.** Docker creates a missing bind-mount target as
>   **root**, and the container — running as you — then can't write to it.
>   `mkdir -p ./data/storage`. A
>   `Permission denied` on `/data/protops-storage` is this.
> - **If your user isn't 1000:1000** (`id -u`, `id -g`), copy `.env.example` to
>   `.env` and set `UID`/`GID`; compose reads `.env` automatically. The defaults
>   suit the first account on most Linux installs.

#### Current limitations

- **DB data isn't persisted.** `postgres` has no named volume, so
  `docker compose down` + `up` starts from an empty database, while
  stored files live in `./data/storage` on your machine and survive `down -v`
  (remove them with `rm -rf ./data/storage`).
- **`api` doesn't wait for migrations.** On a fresh DB, run `migrate`
  before using endpoints that touch tables (`/api/health` doesn't).
- **The image is built per service.** Three `build: .` services build
  (from cache) three identical images, and `up --build` only rebuilds
  `api`'s; hence `run --rm --build migrate` / `seed` everywhere in this
  README. An `image: protops:local` tag on each would share one image.

### Docker images: versioning and shipping

A run must use **exactly the code and the model it recorded**, on whatever machine a runner is on.
Docker tags like `latest` move, so protops never trusts a tag: it **pins** an immutable reference at
submit and records it. *(a run pins the image locally, `images push` adds the registry.)*

#### From code to a running container: build, push, pull, update

* The code in your repo never runs on a GPU machine as files. It is **copied into a Docker image**, the image
is **pushed** to a registry, and every machine **pulls** it. Whatever the setup, the path is the same:

```mermaid
flowchart LR
    %% INPUT
    Repo["the repo<br/>src/ · Pipfile.lock · Dockerfile"]

    %% BUILD
    Build["docker build<br/>--build-arg GIT_SHA=&lt;commit&gt;"]
    Local["local image<br/>protops:latest<br/>(code + deps + commit baked in)"]

    %% SHIP
    Push["protops images push runner<br/>tags it &lt;commit, 12 chars&gt;<br/>refuses a dirty checkout"]
    ECR[("registry (ECR)<br/>protops:&lt;commit&gt;<br/>protops:latest")]
    Latest["apply.sh points<br/>:latest at it"]

    %% PULL
    subgraph Pull["Pull: who fetches it, and when"]
        Host["API host<br/>once, at first boot"]
        VM["GPU VM<br/>every time SkyPilot starts one"]
        Box["lab box<br/>over ssh (docker save | load)<br/>or from a registry"]
    end

    %% FLOW
    Repo --> Build --> Local --> Push --> ECR
    Latest --> ECR
    ECR -->|"docker pull :latest"| Host
    ECR -->|"docker pull :&lt;commit&gt;"| VM
    Local -.->|"no registry"| Box
    ECR -.->|"with a registry"| Box

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Build,Push,Latest,Host,VM,Box app
    class ECR,Local data
    class Repo client
```

**1. Build: the repo becomes an image.** `protops build runner` follows the
[`Dockerfile`](../Dockerfile), top to bottom:

> [!NOTE]
> **Why `protops build runner` and not a bare `docker compose build`?** A run must be able to say *what code made it*.
> The image has no `.git` folder, so the only way it can know its commit is to be told at build time. `protops build runner`
> reads this checkout's commit (`git rev-parse HEAD`), passes it as `--build-arg GIT_SHA=<commit>`, and the
> [`Dockerfile`](../Dockerfile) bakes it into the image twice: as the variable `PROTOPS_GIT_SHA` (every run records it in
> `runs.git_sha`) and as the label `org.opencontainers.image.revision` (`docker inspect protops:latest` shows it without
> running anything). An image built without it works, but cannot say which code it is: `protops login` warns, and runs
> record no commit. Only committed changes are recorded: an uncommitted edit is built into the image but not named by the
> commit. `protops up` and `scripts/cloud/restart_api.sh` stamp the commit the same way.

| Dockerfile step | What it puts in the image | Why in this order |
|---|---|---|
| `FROM python:3.11.7-slim` | Python and nothing else | a small, pinned base |
| `COPY Pipfile Pipfile.lock` + `pipenv install --system --deploy` | the exact dependency versions | before the code, so Docker **reuses this layer** (and skips the slow install) while only your code changes |
| `COPY src/ alembic/ alembic.ini pyproject.toml` | **a copy** of the protops code and the DB migrations | after the dependencies, because this is the part that changes most |
| `ARG GIT_SHA` → `ENV PROTOPS_GIT_SHA` | the commit, recorded on every run (`runs.git_sha`) | `.git` is not copied in, so the commit has to be passed in at build time |
| `ENTRYPOINT … CMD ["serve"]` | one entry point, many roles (`serve`, `migrate`, `runner`, …) | the role is chosen when the container starts, so there is one image to ship |

The image holds a **copy** of `src/`: editing a file on your disk changes nothing in a running container, and nothing in
an image you already built. Only a new `docker build` does. A model has its own image (`protops build <name>`),
built the same way from `models/<name>/` and separate from this one.

**2. Push: the image goes to the registry.** `protops images push runner` takes the local `protops:latest`, adds the name
`<registry>/protops:<commit, 12 characters>` and uploads its layers (only the ones the registry lacks). It prints the image
by **digest** (`@sha256:…`), an address that can never mean different code. It refuses a checkout with uncommitted
changes, because a tag must name code anyone can check out, and it does **not** build: it pushes whatever `protops:latest`
is *right now*. In the cloud, `scripts/cloud/apply.sh` runs this for you (its last step) and then moves the tag `latest`
to the same image, which the API host's boot script pulls.

**3. Pull: who fetches it, and when.**

| Machine | Pulls | When |
|---|---|---|
| **Local** (A) | nothing | the image is already on your disk (`docker compose build`) |
| **Lab box** (B) | nothing, or the registry's image | with `--to ssh:user@box` the image is streamed over ssh (`docker save \| ssh … docker load`) and **never pulled**; with a registry, when a runner starts and the image is missing |
| **Cloud API host** (C) | `protops:latest` | at first boot (its boot script retries up to 20 min, because the push comes after the host starts), and again on every `scripts/cloud/restart_api.sh` |
| **Cloud GPU VM** (C) | `PROTOPS_IMAGE`, the hub's setting: `protops:latest` in your registry, the image the API host runs | **every time** SkyPilot starts one, before its runner starts |
| **A model's image** | `protops-model-<name>` by its pinned digest | by the runner, when a shard starts and the image is not on that machine |

**4. When the code changes: nothing updates by itself.** A running container keeps the code it started with. To roll a
change out, repeat build → push, then make the machine start from the new image:

| Setup | After you edit code | What replaces the old code |
|---|---|---|
| **Local** | `protops build runner` | `docker compose up -d api` recreates the API container. A runner already running keeps the old code; the next `runner start` uses the new image. |
| **Lab box** | commit, build, `protops images push runner --to ssh:user@box` | on the box: `docker compose up -d api` (the API restarts safely, runners wait for it). New runners use the new image. |
| **Cloud** | commit, then `scripts/cloud/restart_api.sh aws --env protops_aws.env` (builds and pushes the runner image, points `latest` at it) | **API host**: the script asks it over SSM to pull the new image and restart the API (about 5 minutes; nothing is rented, the host is not replaced). **GPU VMs**: they pull the same `latest` (`PROTOPS_IMAGE`), so one shipped image updates both. |
| **A model** | `protops build <name>`, then `protops images push <name>` | a **new run** pins the new digest. A run already submitted keeps the digest it recorded: that is the point of pinning. |

**Two things to watch:**
- **Commit before you ship.** The push tags the image with your checkout's commit and refuses a dirty checkout, so a
  change that is not committed cannot reach the cloud. a bare `docker compose build` does **not** pass `GIT_SHA`:
  use `protops build runner`, or let `scripts/cloud/restart_api.sh` build for you.
- **`latest` is a floating tag.** The API host and every VM pull `protops:latest` from your registry, so a push changes
  what the next VM runs. A run records the commit it was submitted from (`runs.git_sha`), not the exact image a rented VM
  pulled; recording that is a known follow-up.

**Two kinds of images**

| | Runner image | Model image |
|---|---|---|
| Name | `protops` (one image, many roles: `serve`, `runner`, …) | `protops-model-<name>`, one per model (`esm-if` → `protops-model-esm-if`) |
| Built by | `docker compose build` → `protops:latest` | `protops build <name>` → `:<short sha>` and `:latest` |
| Version | the git commit, baked in at build (`GIT_SHA` build arg → `runs.git_sha`) | its **digest**, pinned at submit (`runs.model_image`); name and version also come from its own `/metadata` |
| Started by | a **launcher** (`local`, `ssh`) | the **runner**, as a sibling container, once per shard |

**The life of an image**

```mermaid
flowchart LR
    %% INPUT
    Build["build<br/>compose build · protops build"]

    %% APPLICATION
    subgraph Ship["Ship · protops images push"]
        Reg["registry<br/>name:&lt;commit, 12 chars&gt;<br/>returned as name@sha256:…"]
        Ssh["ssh<br/>docker save | ssh box docker load"]
    end

    Pin["submit pins the model<br/>→ runs.model_image<br/>(a digest, never a tag)"]

    subgraph Use["Where a runner runs"]
        Have{"image already<br/>on this machine?"}
        Pull["pull it<br/>(only if it has a registry)"]
        Start["start the model<br/>(or the runner, for a launcher)"]
        Refuse["refuse, naming the fix:<br/>protops images push …"]
    end

    %% FLOW
    Build --> Reg
    Build --> Ssh
    Build --> Pin
    Reg --> Pin
    Pin -->|every shard starts exactly this| Have
    Have -->|yes| Start
    Have -->|no| Pull
    Pull -->|found| Start
    Pull -->|not in a registry| Refuse

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class Reg,Ssh,Have,Pull,Start app
    class Pin data
    class Refuse external
    class Build client
```

**The rules**

1. **A tag is a label, a digest is the version.** `latest` is only a convenience for building and
   running by hand. At `submit`, a model image is resolved to an immutable reference and stored on the run.
   If someone rebuilds `latest` afterwards, the run's shards still start the pinned one.
2. **What gets pinned** (`--model <image>`):

   | The image is… | Pinned to | Runs where |
   |---|---|---|
   | on this machine and was pushed to a registry | its registry digest, `ghcr.io/you/protops-model-esm-if@sha256:…` | any machine (it can pull it) |
   | on this machine, never pushed | its local digest, else its image id | only machines that have it (`images push --to ssh:`) |
   | not here, but named in a registry (`ghcr.io/you/…:tag`) | the digest that registry serves for that tag | any machine |
   | nowhere | `submit` refuses, saying how to build, pull or push it | |

   A `--model-endpoint` run has no image: it is pinned by the endpoint's `/metadata` fingerprint instead.
3. **Pushed tags name code, not "whatever was on my disk".** `images push` tags with the checkout's
   commit (first 12 characters) and **refuses a checkout with uncommitted changes**, so any tag can be
   checked out and rebuilt. Logging in to the registry is `docker login`'s job, not protops'.
4. **Two ways to ship.** With a **registry** (`PROTOPS_REGISTRY=ghcr.io/you`) every machine pulls what it
   lacks, and the pin works everywhere. Without one, `--to ssh:user@host` runs `docker save | ssh host
   docker load`: the image keeps its name and id there, but the pin is only valid on machines you loaded it on.
5. **Which runner image a launcher starts**: `PROTOPS_IMAGE` if set; else, with `PROTOPS_REGISTRY` and a
   clean checkout, `$PROTOPS_REGISTRY/protops:<commit>`; else `protops:latest`. The runner image is
   *infrastructure* (it runs the loop), so it follows your checkout; the **model** image is the science,
   so it follows the pin.
6. **A missing image never shows a raw Docker error.** The runner (for a model) and the ssh launcher (for
   the runner) check for the image, pull it when it comes from a registry, and otherwise stop with the
   exact fix: *"built on another machine: `protops images push <name> --to ssh:<box>`, or push it to a
   registry"*.
7. **The run records what ran**: `runs.git_sha` (the protops code), `runs.model_image` (the pinned model),
   and the model's own name and version from its `/metadata` (never the image tag).

**Process, step by step**

```bash
# 1. build (once per change)
protops build runner                                      # the runner image: protops:latest, stamped with this commit
protops build esm_if                                      # protops-model-esm-if:<short sha> and :latest

# 2a. with a registry: push once, pin by digest, every machine can pull
export PROTOPS_REGISTRY=ghcr.io/you && docker login ghcr.io
git commit -am "..."                                               # a dirty checkout is refused
protops images push runner                                         # prints the image; the API starts runners from it when its own PROTOPS_IMAGE is that (by default: the image of its own commit)
protops images push esm-if                                         # prints the model digest to submit with
# submit with the pinned image the push printed
protops run submit --model ghcr.io/you/protops-model-esm-if@sha256:… --task score --structures STR-31

# 2b. no registry: load the images on the lab box over ssh, then submit with the local image
protops images push runner --to ssh:alice@lab-1
# ship the model image to the lab box over ssh
protops images push esm-if --to ssh:alice@lab-1
protops run submit --model protops-model-esm-if:latest --task score --structures STR-31   # pinned to its local digest/id
```

The launcher-side details (the `ssh` launcher, the lab box) are in the
[launchers README](../src/protops_launchers/README.md#images-getting-them-where-runners-run).

#### Reproduce a run

A finished run can be run again with **the same inputs and the same model
image**, or you are told exactly what is missing. The promise is the same *recorded images*, not a bit-identical rebuild.

```mermaid
flowchart LR
    %% INPUT
    Cmd["protops run reproduce RUN-7"]

    %% APPLICATION
    Info["what RUN-7 was made of<br/>model image digest · built-from commit<br/>runner image · inputs · shards"]
    Have{"model image<br/>still exists?"}
    Copy["API copies the run<br/>→ RUN-8 (queued)<br/>same inputs, shards, params, image"]
    Can{"--rebuild and a<br/>clean commit label?"}
    Build["rebuild in a temporary<br/>git worktree at that commit"]
    Cmp["️ compare with the<br/>recorded digest"]
    Stop["stop, say what is missing<br/>and how to fix it"]

    %% FLOW
    Cmd --> Info --> Have
    Have -->|yes| Copy
    Have -->|no| Can
    Can -->|yes| Build --> Cmp
    Cmp -->|"identical, or different (reported)<br/>the run records the new image"| Copy
    Can -->|no| Stop

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Info,Have,Can,Build,Cmp app
    class Copy data
    class Stop external
    class Cmd client
```

```bash
protops run reproduce RUN-7                  # RUN-8: same inputs, shards, parameters, pinned model; queued, nothing started
protops run reproduce RUN-7 --rebuild        # the model image is gone from every machine and registry: build it again
protops runner start --run RUN-8             # then start it like any run (the API starts runners from its own runner image, set by its PROTOPS_IMAGE; RUN-7's may differ)
```

What makes it possible, recorded on every run:

| Recorded | Where | Comes from |
|---|---|---|
| the model image **digest** | `runs.model_image` | pinned at `submit` (the rules above) |
| the **commit** the model image was built from, and whether the tree was dirty | `runs.build_record` | the image's OCI labels `org.opencontainers.image.revision` and `protops.build.dirty`, written by `scripts/build_model.sh` (read at submit, on the machine that has the image) |
| the **runner image** each runner started from | `runners.image` | `PROTOPS_RUNNER_IMAGE`, set by the launcher when it starts the runner container |
| the protops code commit | `runs.git_sha` | already there |
| the inputs, shards and parameters | `run_inputs`, `run_shards`, `runs.params` | already there: the copy uses these rows, **not** the arguments as typed (`--sequences variants.fasta` is a path on someone's laptop) |

`status` shows `image:   built from 66e6067b5a53` for such a run; `protops run reproduce` prints the same facts and whether
the model image still exists (`present` / `MISSING`) before it does anything.

**What a rebuild is, and is not.** With `--rebuild`, `reproduce` checks out the recorded commit into a temporary
`git worktree` (your checkout is never touched), builds `models/<name>/Dockerfile` as it was then, labels it the same way,
and compares the new digest with the recorded one. It prints `identical` or `DIFFERENT` and never assumes equality:
layer timestamps alone make a rebuilt image differ from the original, even from the same commit. What *is* pinned, so a
rebuild starts from the same ingredients: the base image of every Dockerfile by digest (`FROM python:3.11.7-slim@sha256:…`,
refresh with `docker buildx imagetools inspect python:3.11.7-slim`) and the ESM-2 weights by Hugging Face revision. Not
rebuilt: the runner image (only named; point `PROTOPS_IMAGE` at it) and `--model-endpoint` runs (no image: the endpoint
must still answer as before).

**Limits, stated plainly.**
- A run from **before** build commits were recorded, or an image built without a commit label (or with uncommitted changes), has no build
  record: it can be re-run while its image exists, but not rebuilt.
- The commit has to be in your checkout (`git fetch` first), and the registry may have **expired** the old image: keeping
  the images that runs point at is the cloud's job (ECR lifecycle), tracked as the follow-up to this change.
- A **rebuilt** image exists only on the machine that rebuilt it (a local tag). A runner there can use it; a lab box or the
  cloud cannot pull it, so reproduce a run that must run elsewhere while its original image is still in the registry.
- The cloud's SkyPilot launcher does not yet set `PROTOPS_RUNNER_IMAGE`, so `runners.image` is empty there; local and ssh runners fill it.

### Model harness

`src/protops_model_harness/` is the shared layer every model image runs. A model supplies one adapter: `load()` loads the weights once,
and each task it can do is one method marked `@task("generate")` /
`@task("score")` (the registered tasks, `protops_core.tasks`), yielding
`SequenceRecord`s. One model can do several tasks (contract v2).
The harness serves it over HTTP:

| Endpoint | Returns |
|---|---|
| `GET /health` | 200. The model is loaded before the port opens. |
| `GET /metadata` | `{name, version, tasks, prep, contract_version}`; `tasks` comes from the adapter's `@task` methods, `prep` is the model's bleaching recipe |
| `POST /run` | 202. Body is `{"task": "score", "items": [...], "params": {}}`; a task the model doesn't declare gets 422. One job per container; a second call gets 409. |
| `GET /results?since=<cursor>` | `{items, next_cursor, done, produced_count, total_expected}`, 500 items per page. Asking for `since=X` frees everything before X, so an earlier cursor then gets a 400. If the adapter fails, the items produced so far still page out, then the next poll returns 500. |

Model images copy it in from `src/`; it's not a pip package (see
[models/README.md](../models/README.md)).
[`src/protops_model_harness/README.md`](../src/protops_model_harness/README.md)
has the architecture diagram, a run's sequence diagram, and how to write
an adapter.

One-liner: serve a toy "score by length" model on :8765, then poke it:

```bash
# a model in a dozen lines: serve a toy adapter that scores sequence length, on port 8765
PYTHONPATH=src pipenv run python -c "
from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import ModelInfo, serve, task
class LengthAdapter:
    def load(self): pass
    @task('score')
    def score(self, items, params):
        for i in items:
            yield SequenceRecord(item_id=i.item_id, sequence=i.sequence,
                                 scores=[ScoreValue('length', float(len(i.sequence)))])
serve(LengthAdapter(), ModelInfo(name='length', version='0.1'), port=8765)
"
# ask it who it is
curl localhost:8765/metadata
# submit a scoring job
curl -X POST localhost:8765/run -H 'content-type: application/json' \
  -d '{"task":"score","items":[{"item_id":"s1","sequence":"MKTAYIAK"}],"params":{}}'
# fetch the results
curl "localhost:8765/results?since=0"
```

### Model images (`models/`)

Each model is one folder, `models/<name>/`, containing `adapter.py`,
`main.py` and `Dockerfile`. See [`models/README.md`](../models/README.md) for how to
add one and for the real models (`esm_if`, `esm2`). Images are built from the
repo root so the Dockerfile can copy the harness from `src/`.

The mock model proves the plumbing with no ML. Like a real multi-task model
(ESM-IF), it does both tasks in one image:

| Model | Task | Output | Params |
|---|---|---|---|
| `mock-model` | `score` | `length` and `hydrophobic_fraction` for each input | `delay_s` |
| `mock-model` | `generate` | `num_per_input` point mutants per input (default 2), each linked to its input item | `num_per_input`, `seed`, `delay_s` |

`delay_s` sleeps before each item, so a run lasts long enough to watch or
cancel it.

```bash
# build an image  ->  protops-model-mock-model:<git sha> + :latest
protops build mock_model

# run it and walk /health, /metadata, /run, /results until done
scripts/smoke_model.sh mock_model 8790 score && scripts/smoke_model.sh mock_model 8790 generate

# both scripts log every step (and every /results poll) to stderr; a failure names its step.
# VERBOSE=1 also traces each shell command, for debugging the scripts themselves:
VERBOSE=1 scripts/smoke_model.sh mock_model

# or keep it running for manual poking / --model-endpoint (compose `models` profile)
docker compose --profile models up -d mock-model      # :8101, score + generate
```

**Wrapping a new model.** Run the `/create-model-wrapper` skill in Claude
Code. It ships with this repo, so there's nothing to install
([details](../models/README.md#adding-a-model)). Or run just the scaffold it
starts from:

```bash
# write the starting scaffold for a new model (the /create-model-wrapper skill does more)
pipenv run python scripts/new_model.py <name> --source <hf id | git url | image> \
  --source-type huggingface --task score      # writes models/<name>/ with TODO(create-model-wrapper) markers
```

### Query the DB directly

Outside the API, query `protops-db` directly.

**Python (SQLAlchemy)** is the supported interface, using the `SequenceRow`
domain class. `src/` isn't packaged yet, so it needs `PYTHONPATH=src` (the
same setting pytest's own `pyproject.toml` config uses):

```bash
# add a reference sequence and read it back with SQLAlchemy
DATABASE_URL="postgresql+psycopg2://postgres:postgres@localhost:5433/protops" \
PYTHONPATH=src pipenv run python -c "
from protops_db.database import make_engine, make_session_factory
from protops_db.models import SequenceRow

engine = make_engine()  # reads DATABASE_URL
Session = make_session_factory(engine)

with Session() as session:
    ref = SequenceRow.new_reference('MKT...', source='uniprot', organism='Homo sapiens')
    session.add(ref)
    session.commit()

    # all reference (imported) sequences — parent_id is null
    references = session.query(SequenceRow).filter(SequenceRow.parent_id.is_(None)).all()
    for seq in references:
        print(seq.id, seq.source, seq.sequence[:10])
"
```

**Raw SQL** for quick ad hoc poking, against the throwaway container from
[Testing](#testing):

```bash
# or ask the database directly with psql inside the container
docker exec protops-pg psql -U postgres -d protops -c \
  "SELECT id, source, organism FROM sequences WHERE parent_id IS NULL;"
```

---

