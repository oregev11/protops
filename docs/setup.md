# Setup: run protops locally, on a lab box, or in the cloud

**[protops](../README.md)** › **[Docs](README.md)** › Setup

*Created 2026-10-13; updated 2026-10-27 (connect a terminal once with `protops login`; one-command start; shorter first steps).*


protops has three setups, described in [How it works: mode of action](how-it-works.md#mode-of-action-local-lab-box-cloud). They differ in one
thing, **which machine the API runs on**: the API holds the access to the database and the files and starts the runners. Your terminal only needs the API's
address (and its key, if it has one). 
The GPU machine runner (that will be started by the API) will hold a short-lived token for its run and nothing else.

| | **A. Local** | **B. Lab box (A local PC reached over over SSH)** | **C. Cloud (AWS only)** |
|---|---|---|---|
| The API (DB + storage + launcher) runs on | your laptop / workstation | the lab box | a small EC2 server (always on) |
| Runner + models run on | your laptop | the box (started by the box's API) | a GPU VM rented for the run |
| Close the laptop? | the run stops (the runner is a container on this machine) | **the run goes on** | **the run goes on** |
| Your terminal needs | the API's address (`protops login`) | the address + the key | the same two |
| GPUs | optional (CPU runs need none) | optional (a CPU-only box works) | rented per run using SkyPilot |
| Costs | $0 | $0 (your own hardware) | ≈ $45/month while the hub exists, plus the GPU VMs while a run is going |

```mermaid
flowchart LR
    %% INPUT
    You["👤 protops CLI<br/>(your laptop)"]

    %% APPLICATION
    subgraph Local["A. Local (this machine)"]
        APIL["🌐 API :8000"]
        RL["⚙️ runner + models<br/>(docker)"]
    end
    subgraph Box["B. Lab box"]
        APIB["🌐 API :8000"]
        RB["⚙️ runner + models<br/>(docker, GPUs)"]
    end
    subgraph Cloud["C. Cloud (your AWS account)"]
        APIC["🌐 API host :443"]
        RC["⚙️ runner + models<br/>(rented GPU VMs)"]
    end

    %% DATA
    DBL[("🗄️ Postgres + 📦 storage<br/>this machine")]
    DBB[("🗄️ Postgres + 📦 storage<br/>on the box")]
    DBC[("🗄️ RDS + 📦 S3")]

    %% FLOW
    You -->|PROTOPS_API_URL=localhost:8000| APIL
    APIL --> DBL
    APIL -->|starts, with a run token| RL
    RL -->|token only| APIL
    You -->|PROTOPS_API_URL=lab-1:8000 + key| APIB
    APIB --> DBB
    APIB -->|starts, with a run token| RB
    RB -->|token only| APIB
    You -->|PROTOPS_API_URL=https://api.you + key| APIC
    APIC --> DBC
    APIC -->|"rents (SkyPilot), run token"| RC
    RC -->|token only| APIC

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class APIL,APIB,APIC,RL,RB,RC app
    class DBL,DBB,DBC data
    class You client
```

> [!NOTE]
> **Nothing to mount, nothing to open.** For runs, your laptop never connects to Postgres and never reads the storage
> folder (only `run prep` and the CLI's catalog imports still would; the web UI does imports through the API): `run result`, `run logs` and the report links all come through the API. So there is no `sshfs`, no
> database port to open on the lab network, and no per-user `~/.protops.env` on the box.

---

## 0. All setups: the tools (once)

A fresh machine first needs the OS packages, Docker, pyenv and pipenv: the
[prerequisites in the README](../README.md#before-you-start-install-the-prerequisites-once-per-machine) install them on Ubuntu.

| Need | Check |
|---|---|
| The prerequisites (Docker, pyenv, pipenv, ...) | the check column of the [README table](../README.md#before-you-start-install-the-prerequisites-once-per-machine) |
| This repo, deps installed | `pipenv install --dev && pipenv run python -c "import Bio; print('ok')"` |

```bash
git clone https://github.com/oregev11/protops && cd protops
pyenv install -s 3.11.7 && pyenv local 3.11.7      # the Python this project pins
pipenv install --dev                               # runtime + dev dependencies
```

Make the `protops` command available in every terminal, from any folder (once). `bin/protops` runs the CLI inside this checkout's
pipenv without changing your working directory, so `--sequences my.fasta` means the file in the folder you are in:

```bash
echo "export PATH=\"$PWD/bin:\$PATH\"" >> ~/.bashrc    # from the repo folder, once; "$PWD/bin" is where bin/protops lives
exec bash                                                  # restart this terminal so the line takes effect
protops --help
```

---

## A. Local setup

**The configuration**, everything on this machine:

```text
Database:         a Postgres container (docker compose, port 5544). Starts with protops up.
Storage:          a local folder, data/storage, mounted into the API. Exists from protops up.
API:              a container (docker compose, port 8000). Starts with protops up.
Runner image:     protops:latest, built once (A.2). A runner container starts from it when a run starts.
Model images:     protops-model-<name>:latest, built once per model (A.2). A model container starts with the run, next to its runner.
Image repository: your machine's local Docker images. No registry.
```

```mermaid
flowchart LR
    %% everything is on this machine
    subgraph Machine["💻 Your laptop / workstation"]
        You["👤 You<br/>protops CLI or browser<br/>http://localhost:8000"]
        API["🌐 API<br/>container, :8000"]
        DB[("🗄️ Postgres<br/>container, :5544")]
        Store[("📦 data/storage<br/>local folder")]
        Runner["⚙️ runner container<br/>protops:latest, holds a run token only"]
        Model["🧬 model container<br/>protops-model-&lt;name&gt;"]
    end

    %% FLOW
    You -->|"submit, start, status, result"| API
    API --> DB
    API --> Store
    API -->|"runner start: docker run"| Runner
    Runner -->|"starts, next to itself"| Model
    Runner -.->|"results, with the token"| API

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,Runner app
    class DB,Store data
    class Model external
    class You client
```

### A.1 Start Postgres and the API, and create the schema

```bash
protops up         # = scripts/up.sh; writes .env once, builds and starts Postgres (:5544) and the API + web UI (:8000), creates the schema
```

What it does, so nothing is magic: it writes the settings `docker compose` needs into `.env` **once** (a secret that signs run tokens,
the group that owns the Docker socket so the API can start runners through it, this machine's name) and never overwrites an `.env`
you already have; then it builds the image, starts the two services, creates the schema and waits until `localhost:8000/api/health`
answers `{"status":"ok"}`. Because the settings live in `.env`, a new terminal needs nothing exported. Keep that file: runs in flight
need the same token secret. It ignores a `PROTOPS_API_KEY` or `PROTOPS_API_URL` exported in your terminal (left there by a cloud login), so a laptop API never inherits a hub's key. (`VERBOSE=1 protops up` shows every command; `--gpus 0,1 --gpu-type A10G` tells the API about your GPUs, A.5.)

### A.2 Build the images

```bash
protops build runner                                    # the runner image, protops:latest; this checkout's commit is stamped into it so a run records what code made it
protops build mock_model                                # build the model image protops-model-mock-model:latest (a fake model: no ML, runs anywhere)
```

`protops build` has two forms, and they build different things:

| Command | Builds | Used for |
|---|---|---|
| `protops build runner` | **the runner image** `protops:latest`, from the repo's own `Dockerfile`. It is not a model: it is the program that serves one run, starts the model container next to itself and sends the results to the API. | every run, whatever the model. Build it once, and again after you change protops' code. |
| `protops build <model-name>` | **a model image** `protops-model-<model-name>:<commit>` (+ `:latest`), from `models/<model-name>/Dockerfile`. | runs of that model. One image per model. |

`<model-name>` must be the name of a folder under `models/` (`mock_model`, `esm_if`, `esm2`, …): the command runs
`scripts/build_model.sh <model-name>`, which stops with the list of valid names if `models/<model-name>/Dockerfile` does not exist.
Run `protops build` with no name to list the models you can build. It works from any folder you are in.

The folder name uses underscores, the image and `--model` use hyphens: `protops build mock_model` makes `protops-model-mock-model`,
and you run it with `protops run submit --model mock-model …` (`protops models list` shows the names you have built).

Why two images and how they are versioned: [Docker images: versioning and shipping](development.md#docker-images-versioning-and-shipping).

### A.3 Connect the CLI to the API (once)

```bash
protops login --url http://localhost:8000      # checks the API answers, then remembers it for every new terminal
```

That is all: no `DATABASE_URL`, no `STORAGE_*`, not even for `run prep` and `sequences|structures import` (the API does those
too; `run prep --model` only needs Docker on your machine to read the model's recipe).

### A.3b Download the structures a run made

```bash
protops structures get --run RUN-5 --out ./structs              # everything the run produced -> ./structs/STR-n.pdb|cif
protops structures get STR-12 STR-13 --out ./structs            # or just these (e.g. the ids your own SQL join picked)
```

Ids and `--run` can be combined (each file once); files already in the folder are skipped (`--overwrite` replaces them).
It goes through the hub's API like every other command: no storage credentials on your machine.

### A.4 Your first run

```bash
# queue a run: nothing starts, nothing costs (the trailing \ means "the command continues on the next line")
protops run submit --model mock-model --task score \
        --sequences tests/fixtures/example.fasta                  # --model: which image scores (the name `protops models list` shows); --task: score existing sequences; prints: RUN-1  <uuid>
# ask the API to start a runner for it: a container on this machine
protops runner start --run RUN-1                                  # RUN-1 is the name printed above
protops run wait RUN-1                                            # blocks until it ends: RUN-1 succeeded — 3 produced
protops run result RUN-1 --format csv --out scores.csv            # the scores into a file: one row per sequence, one column per metric
protops dashboard --open                                          # the web UI: Workloads, and this run's page with downloads and the report
```

The numbers are the ones `submit` prints: on a database that also holds the README's demo data, your first run is RUN-3, not RUN-1.

Or in one command: `protops run submit … --start-runner`. `protops run status RUN-1` shows progress at any time, and its last line
is the run's page on the web UI.

### A.5 GPUs (optional)

- No GPU needed: a run without `--gpu` is a CPU run.
- With NVIDIA GPUs: install the NVIDIA container toolkit (`docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi`
  must work), then `protops run submit … --gpu A10G` (or `any`). The API's own container cannot see your GPUs, so tell
  it what this machine has: add `RUNNER_GPUS=0,1` and `RUNNER_GPU_TYPE=A10G` to `.env` (`RUNNER_GPUS=none` forces CPU), then
  `docker compose up -d api` to restart it. (On a fresh machine, `scripts/up.sh --gpus 0,1 --gpu-type A10G` writes them for you.)

### A.6 Check it works

```bash
protops whoami                                          # the API you are connected to, whether it answers, and whether it runs your code
protops run result RUN-1 --format csv                   # after A.4: one row per sequence with the mock model's scores
PYTHONPATH=src pipenv run pytest tests -q               # optional: the unit suite (no Docker); docs/development.md lists the integration suites
```

### A.7 When something refuses

| Message / symptom | Fix |
|---|---|
| `can't reach the API at http://localhost:8000` | `docker compose up -d postgres api`; `docker compose ps` |
| `the API … refused (401/403)` | the API has a key: `protops login --url …` (it asks for the key) |
| `no API to talk to` | this terminal was never connected: `protops login --url http://localhost:8000` (A.3) |
| `no run RUN-99 (protops run list shows the runs)` | a typo, or the run lives on another API: `protops whoami` says which one you are on |
| `… is not on the machine that runs it yet: protops build <name>` | on a laptop a model is built, not pushed: `protops build <name>` (A.2) |
| `RUN-1 is already succeeded … run reproduce` | `runner start` refuses a run that finished; `protops run reproduce RUN-1` makes a new one (a failed run can be started again) |
| `protops:latest` not found | A.2 (`docker compose build`) |
| `needs 1 GPU(s) …; this machine has 0` | drop `--gpu` (CPU run), or fix the NVIDIA toolkit and `RUNNER_GPUS` (A.5) |
| a run stays `queued` | nothing started it: `protops runner start --run RUN-n` |
| `no image …` for a model | `protops build <name>` |
| the API says no run token can be made | `.env` has no `PROTOPS_TOKEN_SECRET`: run `scripts/up.sh` (A.1) |
| results look stale after a code change | `docker compose build` again (a plain `up` reuses the old image) |

---

## B. Lab box setup

A **lab box** is one shared machine that your lab owns, a workstation or server, with or without GPUs. The API, the database and the
storage live on it, and everyone in the lab reaches it over the network (SSH for the admin, HTTP for the API). Your laptop only submits
runs, so you can close it while the box works.

**The configuration**, everything on the lab box (your laptop holds only the API address and the key):

```text
Database:         a Postgres container on the box (port 5544, closed to the network). Starts with up.sh --lab. (Or a Postgres you already run: B.1b.)
Storage:          a folder on the box, data/storage, mounted into the API (or S3). Exists from up.sh --lab.
API:              a container on the box (port 8000, open to the lab network). Starts with up.sh --lab.
Runner image:     protops:latest on the box, built once (B.1, B.3). A runner container starts from it when a run starts.
Model images:     protops-model-<name>:latest on the box, put there once per model (B.3). A model container starts with the run, next to its runner.
Image repository: the box's local Docker images (filled over ssh), or a registry you choose (PROTOPS_REGISTRY).
```

The lab hub: the **API, the DB and the storage live on the lab box**; laptops reach only the API,
and the box's Docker runs the runners. Submit from the laptop, close it, and the box finishes the run. It costs nothing
but the box. **GPUs are optional:** a CPU-only box works (runs without `--gpu` are CPU runs); a run that asks for a GPU
the box doesn't have is refused, naming the difference.

```mermaid
flowchart LR
    %% INPUT
    subgraph Laptops["💻 Laptops (yours, dana's, …)"]
        CLI["protops CLI<br/>submit / start / status / result<br/>PROTOPS_API_URL=http://lab-1:8000<br/>PROTOPS_API_KEY=…"]
    end

    %% APPLICATION + DATA: all on the box
    subgraph Box["🖥️ lab-1 · the lab box (GPU0, GPU1)"]
        API["🌐 API<br/>container, :8000"]
        DB[("🗄️ Postgres")]
        Store[("📦 data/storage")]
        Runner["⚙️ runner container<br/>holds a run token only"]
        Models["🧬 models<br/>on the box's GPUs"]
    end

    %% FLOW
    CLI -->|"HTTP + key"| API
    API --> DB
    API --> Store
    API -->|"POST /runs/RUN-8/start"| Runner
    Runner -->|"starts"| Models
    Runner -.->|"results, with the token"| API

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,Runner app
    class DB,Store data
    class Models external
    class CLI client
```

What a laptop holds: the API address and the key. What a runner holds: one token for its run. Only the API holds the
DB password and the storage path.

Two roles, two places: an **admin** puts the API (with Postgres and the storage folder) on the box once (B.1), and
**each laptop** points at it (B.2). Because the API runs on the box, it starts runners with its **local** launcher
(the box's own Docker): there is no ssh from your laptop to the box for runs.

### B.0 Optional: rent the lab box on AWS
This is only used for development testing when no server was available. For best use of aws refer to section C.

No workstation or server to hand? [`scripts/lab/ec2_labbox.sh`](../scripts/lab/README.md) rents one GPU EC2 box (g5.xlarge, ~$1/h)
and copies this repo onto it, with no GitHub login. Skip this step if you already have a machine.


```bash
scripts/lab/ec2_labbox.sh up       # launch the box and copy the repo to ~/protops (needs the aws CLI with credentials)
scripts/lab/ec2_labbox.sh ssh      # open a shell on it, then continue with B.1 (no git clone and no GitHub login: the repo is already there)
scripts/lab/ec2_labbox.sh sync     # later, after you edit files on your laptop: copy them to the box again
scripts/lab/ec2_labbox.sh stop     # when idle: no compute cost (the disk is still billed); `destroy` removes everything
```

Settings go in front of `up` as environment variables, all optional:

| Setting | Default | What it does |
|---|---|---|
| `INSTANCE_TYPE` | `g5.xlarge` (1x A10G, ~$1/h) | the machine; a non-GPU type such as `t3.large` (~$0.08/h) gives a CPU-only box with Docker installed on first boot |
| `MAX_HOURS` | never | the box powers off and **terminates** after this many hours, so a forgotten box has a ceiling |
| `DISK_GB` | `200` | disk size (a stopped box keeps its disk, ~$16/month for 200 GB) |
| `AWS_REGION` | `us-east-2` | where the box lives |
| `MY_CIDR` | this machine's public IP `/32` | the only address that may reach ssh and `:8000`; set it if your IP changes or you work from two places |

```bash
INSTANCE_TYPE=t3.large MAX_HOURS=3 scripts/lab/ec2_labbox.sh up   # a cheap throwaway CPU box that ends itself
```

It **bills while it exists**. All commands: [scripts/lab/README.md](../scripts/lab/README.md).

### B.1 On the box, once (admin)

```bash
docker version                                                   # prints client and server versions; an error here = Docker is not installed or not running
# only for GPU runs: the NVIDIA container toolkit; skip it on a CPU-only box
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi   # a throwaway container that lists the GPUs it can see: your GPUs must show up
cd protops                                                       # a box made by B.0 already has the repo in ~/protops (copied from your laptop by `ec2_labbox.sh sync`)
# any other box: git clone https://github.com/oregev11/protops && cd protops   (a private repo asks for a GitHub login; && = only if the clone worked)
scripts/up.sh --lab --gpus 0,1 --gpu-type A10G                   # a CPU-only box: just `scripts/up.sh --lab`
```

`scripts/up.sh --lab` (or `protops up --lab`) does what the next paragraph lists and ends by printing the line your users run, with the key filled in:
`protops login --url http://lab-1:8000` (replace `lab-1` with the box's name or IP as your laptop reaches it), then paste the key it asks for.
It writes `.env` once (mode 600, never overwritten) with:

- `PROTOPS_API_KEY`: the key your users put in their terminals (48 random hex characters; shared, so it is root-equivalent on the box);
- `PROTOPS_TOKEN_SECRET`: signs the run tokens, never leaves the box;
- `DOCKER_GID`: the group that owns the Docker socket (lets the API start runners), and `RUNNER_HOST`: this machine's name;
- `RUNNER_GPUS` / `RUNNER_GPU_TYPE`: the box's GPUs, from `--gpus` / `--gpu-type` (none: a CPU-only box);
- `PROTOPS_RUNNER_API_URL=http://host.docker.internal:8000`: how a runner container reaches the API on this box.

Then it builds the image, starts Postgres and the API, creates the schema and waits for `{"status":"ok"}` on `:8000/api/health`.

- Open **:8000 only** to the lab network (`ufw allow from 10.0.0.0/24 to any port 8000`: the firewall accepts connections to port 8000 from addresses `10.0.0.*` and nobody else; adjust the range to your network). Keep Postgres (:5544) closed
  to everything but the box: nobody but the API needs it. Put TLS in front of :8000 if the network is not yours.
- Change the `postgres` password in `docker-compose.yml` before the box is reachable by anyone else.
- The API container has the box's **Docker socket**, which is root-equivalent on the box (as a runner always was):
  the API key is the key to the box, so give it only to people you would give a shell on it (trust-based in v1).
  The key is shared; identity (`PROTOPS_USER`) is a label.
- Storage is the folder `data/storage` (mounted into the API) or S3 (`STORAGE_TARGET=s3`, `STORAGE_S3_BUCKET`, `AWS_*`
  in the API's environment). Laptops never mount it: files come back through the API.
- `.env` is not `export`ed anywhere: `docker compose` reads that file itself and hands each line to the containers (and `bin/protops` ignores it on purpose, so the key in it does not leak into the CLI).
- **Restarting the API** during runs is safe: runners keep trying and the API gives recent heartbeats a grace window
  (`PROTOPS_RESTART_AMNESTY_S`, 10 min), so nobody is declared dead.
- **Run tokens** live 72 h and are refreshed while a runner beats; rotating `PROTOPS_TOKEN_SECRET` ends the runs in flight.

### B.1b Optional: use a database you already run (remote Postgres)

The default puts Postgres in a container on the box (B.1). If your lab already has a Postgres server (a managed one such as RDS, or a
shared one), point the box's API at it instead: the data then survives losing the box, and several boxes' history sits in one place.

```mermaid
flowchart LR
    %% INPUT
    Laptop["👤 Laptop<br/>CLI + key"]

    %% APPLICATION
    subgraph Box["Lab box"]
        API["🌐 API :8000"]
        Runner["⚙️ Runner + model<br/>GPU"]
    end

    %% DATA
    DB[("🗄️ Remote Postgres<br/>db.example:5432")]
    Store[("📦 data/storage<br/>on the box")]

    %% FLOW
    Laptop -->|HTTP + key| API
    API -->|DATABASE_URL, only here| DB
    API --> Store
    Runner -->|API URL + run token| API

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,Runner app
    class DB,Store data
    class Laptop client
```

Only the **API** ever holds the database address. Runners and laptops still hold none (see the rule in
[Connecting a terminal](#connecting-a-terminal-to-an-api-reference)), so nothing else changes for your users.

```bash
# on the database server, once: an empty database for protops (psql = the Postgres client; use your own admin login)
psql "postgresql://admin@db.example:5432/postgres" -c "CREATE DATABASE protops"
# on the box, once, from the repo folder: same as B.1 plus the address of the database. It goes into .env (mode 600), the local Postgres container is NOT started,
# the schema is created in the remote database, and it prints the key your users need as before
scripts/up.sh --lab --gpus 0,1 --gpu-type A10G \
  --database-url 'postgresql+psycopg2://protops:SECRET@db.example:5432/protops?sslmode=require'
# check: the API answers, and the tables are in the remote database (a list of tables, not "Did not find any relations")
docker compose logs api | tail -3 && psql "postgresql://protops:SECRET@db.example:5432/protops?sslmode=require" -c '\dt'
```

- The URL starts with `postgresql+psycopg2://` (the driver protops uses). `?sslmode=require` makes the connection encrypted; keep it for any
  server that is not on the box's own network.
- The box must reach `db.example:5432` (firewall or security group: allow the box's address, nobody else). Postgres 16 is what protops is tested on.
- `up.sh` writes `PROTOPS_API_DATABASE_URL=` and an empty `PROTOPS_API_CONSOLE_DATABASE_URL=` into `.env`. (The names are special on purpose: `docker-compose.yml` reads them, and never a plain `DATABASE_URL` exported in your terminal, so a test database can never become the API's.) The empty one turns the web UI's read-only **SQL console** off:
  its login is created only in the box's own container database.
- Re-running `up.sh` later is safe (it upgrades the schema); a **different** `--database-url` than the one in `.env` is refused, so you cannot
  point a box at another database by accident. To move, edit `.env` yourself and run `docker compose up -d --no-deps api`.
- The URL holds the database password: it lives only in `.env` on the box (never commit it; `bin/protops` ignores that file on purpose).
- *Unverified by me:* the compose wiring and `up.sh` are covered by unit tests and `docker compose config`; a real lab box with a real remote
  Postgres was not run.

### B.2 On each laptop, once

```bash
protops login --url http://lab-1:8000   # lab-1 = the box's name or IP, as your laptop can reach it; it asks for the key B.1 printed (hidden)
protops whoami                                  # check: the API, whether it answers, that it takes your key, and whether it runs the code you have checked out
```

`protops whoami` tells you *where* a problem is: `can't reach` is the network or the box (is `:8000` open to your laptop? B.1), `refused` is the key.
(`protops run list` also works as a check: a list, or "no runs", means you reached the API and the key was accepted.)

`protops login` remembers both (see [Connecting a terminal](#connecting-a-terminal-to-an-api-reference)), so the next terminal is connected already. It asks for the key, hidden (`--key` is for scripts).

### B.3 Put the images on the box

```bash
# no registry: over ssh. Under the hood: docker save (image → a stream of bytes) | (pipe) ssh … docker load (bytes → image on the box)
protops images push runner --to ssh:alice@lab-1          # the runner image; alice@lab-1 = user alice on the box, via your ssh key
protops images push mock-model --to ssh:alice@lab-1      # the model image; afterwards `--model mock-model` finds it
# with a registry: export PROTOPS_REGISTRY=ghcr.io/you (docker login first), then the same commands without --to
```

How tags, digests and pins work: [Docker images: versioning and shipping](development.md#docker-images-versioning-and-shipping).

### B.4 Your first run on the box

```bash
protops run submit --model mock-model --task score \
        --sequences tests/fixtures/example_12.fasta --shards 4        # --shards 4: split the work in 4 pieces runners can take; a GPU box: add --gpu any (or A10G)
protops runner start --run RUN-1 --n-parallel 2                    # the API starts 2 runners on the box and waits until they registered
# close the laptop if you like; later, from any terminal with PROTOPS_API_URL (and the key) set:
protops run status RUN-1                                           # queued / running / succeeded
protops run result RUN-1 --format csv                              # download the scores
protops dashboard --open                                          # open the web UI in your browser → Workloads: hosts, GPUs and who holds them
```

`protops run shell RUN-1` (a shell next to its model) opens a container, so run it **on the box**
(`ssh lab-1`, then the same command); from a laptop it tells you where the run is.

CPU-only box: submit **without** `--gpu`. A run that asks for a GPU the box doesn't have is refused, naming
the difference. GPUs busy (another user's runner holds them): add `--wait 30m` to `runner start`.

### B.5 Check it works

```bash
scripts/lab/smoke.sh --env ~/.config/protops/env --ssh alice@lab-1 --gpu any     # on the real box: 8 items, 2 models at a time, never two on one GPU
scripts/lab/smoke.sh --env ~/.config/protops/env --ssh alice@lab-1 --gpu cpu     # the same on a CPU-only box
```

### B.6 When something refuses

| Message | Fix |
|---|---|
| `can't reach the API at http://lab-1:8000` | the address, the firewall (B.1), `docker compose ps` on the box |
| `the API … refused (401/403)` | the key is missing or wrong: `protops login --url http://lab-1:8000` (B.2; it asks for the key) |
| `no API to talk to` | this terminal was never connected: B.2 |
| `no run RUN-99 (protops run list shows the runs)` | a typo, or the run lives on another API: `protops whoami` |
| `RUN-1 is already succeeded … run reproduce` | `runner start` refuses a finished run; `protops run reproduce RUN-1` makes a new one |
| `protops:latest isn't on … ` / `no image …` | `protops images push runner --to ssh:alice@lab-1` (B.3) |
| `… needs 1 free GPU(s) on lab-1; 0 free: GPU0 RNR-8 (dana, RUN-8) …` | `--wait 30m`, or ask dana |
| `needs 1 GPU(s) …; this machine has 0` | the box's `RUNNER_GPUS` in `.env`, then `docker compose up -d api` (B.1) |
| a runner can't reach the API | `PROTOPS_RUNNER_API_URL` in `.env`: the address a *container* uses for the box |
| the API can't make run tokens (503) | `PROTOPS_TOKEN_SECRET` is not set on the API (B.1) |

**API on another machine than the GPUs?** The API can also start runners on a box over ssh (`PROTOPS_LAUNCHER=ssh`,
`PROTOPS_SSH_TARGET=alice@lab-1`, key-based ssh from the API's machine). That needs an `ssh` client there, which the stock
API image does not ship: run `serve` from a checkout (`pipenv run python -m protops_app.entrypoint serve`) or add
`openssh-client` to your image. The box then needs one file, `~/.protops.env`,
saying where the API is (`PROTOPS_API_URL=http://<api host>:8000`, as the box reaches it) and, optionally, its own
`RUNNER_*` settings. The run token reaches the container over the ssh connection (never in a command line); the box
holds no DB or storage setting. It is an API setting, not a CLI flag.

---

## C. Cloud setup (AWS)

**The configuration**, all in your AWS account:

```text
Database:         RDS Postgres. Always on, created by apply.sh (C.1).
Storage:          an S3 bucket. Always on, created by apply.sh.
API:              the small EC2 server, with HTTPS. Always on, created by apply.sh.
Runner image:     in ECR, pushed once by apply.sh. A rented GPU VM pulls it when a run starts.
Model images:     in ECR, pushed once per model (C.2.1). The VM pulls and starts the model container with the run.
Image repository: ECR, your AWS Docker registry. Always on, created by apply.sh.
```

```mermaid
flowchart LR
    %% INPUT
    You["👤 You, on your laptop<br/>protops run submit / status / result<br/>(PROTOPS_API_URL + PROTOPS_API_KEY)"]

    %% APPLICATION: always on
    subgraph Hub["🏗️ The hub: always on, ≈ $1.50/day (created by apply.sh)"]
        API["🌐 API host<br/>EC2 + HTTPS"]
        DB[("🗄️ Database<br/>RDS Postgres")]
        S3[("📦 Files<br/>S3 bucket")]
        ECR[["🐳 Image registry<br/>ECR"]]
    end

    %% EXTERNAL: only while a run goes
    subgraph Run["🚀 Only while a run goes (rented per run)"]
        Sky["⚙️ SkyPilot<br/>rents and deletes VMs"]
        VMs["🖥️ GPU VMs<br/>runner + model"]
    end

    %% FLOW
    You -->|"1. HTTPS + API key"| API
    API -->|"only the API reads/writes data"| DB
    API --> S3
    API -->|"2. runner start: rent K VMs"| Sky
    Sky -->|"3. launch, later terminate"| VMs
    ECR -.->|"4. VMs pull the runner + model images"| VMs
    VMs -->|"5. results, with a run token only"| API

    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    class You client
    class API app
    class DB,S3,ECR data
    class Sky,VMs external
```

How to read it: (1) every command you type goes to the API over HTTPS with the key; (2) `runner start` asks SkyPilot,
inside the API host, for K GPU VMs; (3) SkyPilot launches them and deletes them when the run ends; (4) each VM pulls the
runner and model images from ECR; (5) the VMs send results back to the API with a short-lived run token. They never see the
database or the bucket.

> **This setup is for AWS only.** It builds everything in **your own AWS account**: Terraform creates the always-on
> servers once, and SkyPilot rents a GPU VM on AWS for each run. Google Cloud, Azure and other providers are not supported yet (they are planned and should be easy to add).
> You need an AWS account you are allowed to spend in. The always-on part bills about **$1.50 a day** until you remove it (C.6).

**How to read this part.** Follow the steps in order, top to bottom. Each step says what you do, why, and what you should
see. Every command has a comment above it that explains it. C.5 lists the errors you may meet and their fixes; C.7 is
background, and C.8 (your own name for the API) and C.9 (every setting) are reference: you can skip them.

| Step | What you do | How often | Time | Cost |
|---|---|---|---|---|
| [C.0](#c0-prerequisites-once) | install the tools, create an AWS login, choose a region, **ask AWS for GPU quota** | once | AWS reviews the quota request: hours to days | $0 |
| [C.1](#c1-create-the-hub-once-admin) | create the hub with `apply.sh` | once | the database alone takes ~5 min | **≈ $1.50/day from here** |
| [C.2](#c2-connect-your-terminal-once) | connect your terminal to the hub (`protops login --from protops_aws.env`) | once | seconds | $0 |
| [C.2.1](#c21-put-a-model-image-in-ecr-once-per-model) | push a model image to your AWS registry | once per model | minutes for a GB-sized image | cents/month |
| [C.3](#c3-your-first-run-on-the-cloud) | submit a run, rent a GPU VM, download the result | every run | 4-6 min until the VM works (measured) | a few cents |
| [C.6](#c6-tear-it-all-down) | **remove everything** when you are done | once | waits up to 5 min for GPU VMs to go | stops the bill |
| [C.8](#c8-the-address-of-the-api-optional) | your own name for the API (optional, default: nothing to do) | once | | $0 |
| [C.9](#c9-everything-you-can-set-reference) | every setting of the hub in one place (reference: you do not need it to start) | when you want to change something | | $0 |

### What you are building

**The hub** is the always-on part, in your AWS account: one small server running the API (with HTTPS), a database, a bucket
and a Docker registry. `scripts/cloud/apply.sh aws` creates it and `scripts/cloud/destroy.sh aws` removes it. **A GPU VM is
not part of the hub:** the API rents one for each run and deletes it when the run ends. As on the lab box, **only the API
holds the database and the storage**: your laptop knows the API's address and key, a rented VM knows that address and one
short-lived run token. `protops run submit` never spends money; `protops runner start` is what rents VMs.

**Status:** run against a real AWS account on 2026-10-21 (a mock run on a rented T4, the teardown, a reproduce). Not yet run: `--spot`
(a new account has 0 spot quota), an `esm2` run, and the teardown's SkyPilot cleanup with a live controller.

### What it costs

| Billed | While | Rough price (the scripts' own estimates) |
|---|---|---|
| API host (`t3.medium`), database (RDS `db.t4g.micro`), disk, registry (ECR), bucket (S3) | **as long as the hub exists**, even with no run | ≈ $45/month |
| GPU VMs | only between `runner start` and the run's end | the instance's price × number of VMs × hours (one T4 for a mock run: a few cents) |
| SkyPilot's jobs-controller VM (`c6i.large`) | while any SkyPilot job exists; it deletes itself after 10 idle minutes | about 8 cents an hour |

Three caps protect you. Terraform writes them into the hub's settings (`infra/aws/settings.tf`), and the API checks them
before it rents anything (`src/protops_service/guards.py`):
- `max_nodes` = 4: the most VMs one `runner start` may ask for.
- `max_lifetime` = 6h: after that every runner hands its work back and its VM stops.
- `monthly_budget_usd` = 50: no new VMs once this month's estimate reaches it.

Change them with `-var` or `infra/aws/terraform.tfvars`, then re-run `apply.sh`. Give `BUDGET_EMAIL` in C.1: it creates an
AWS Budgets alarm that emails you, a safety net outside protops. **A hub you do not use still bills:** the only way to stop
paying is C.6.

### C.0 Prerequisites (once)

> [!NOTE]
> The defaults need no decisions: finish C.0, then go straight to [C.1](#c1-create-the-hub-once-admin).
> The cloud is configured with environment variables and Terraform `tfvars` files; [C.9](#c9-everything-you-can-set-reference), at the end, lists every one.

Four things, in this order: the tools on your laptop, an AWS login, a region, and GPU quota. Start the quota request
(C.0.d) the same day: AWS has to review it.

#### C.0.a Install the tools on your laptop

The commands are for Ubuntu or WSL. On a Mac, use `brew install awscli` and `brew tap hashicorp/tap && brew install hashicorp/tap/terraform` instead of the two
blocks below (Homebrew's own `terraform` is too old).

First the repo, Python, Docker and the `protops` command, from [section 0](#0-all-setups-the-tools-once):

```bash
# check that Docker is installed and its daemon runs: it prints a Client AND a Server section (section 0 shows how to install it)
docker version
# check that pipenv is installed (section 0: pyenv + pipenv)
pipenv --version
# from the repo folder: install protops' Python dependencies, including the dev tools the scripts use
pipenv install --dev
# make `protops ...` run the CLI of this checkout from any folder (once; the new terminal is the one that has it)
echo "export PATH=\"$PWD/bin:\$PATH\"" >> ~/.bashrc && exec bash
```

Then the two programs only the cloud setup needs, the **AWS CLI** (it talks to your AWS account) and **Terraform** (it
creates the hub):

```bash
# curl downloads files, unzip unpacks the AWS CLI installer
sudo apt-get update && sudo apt-get install -y curl unzip
# download the official AWS CLI v2 installer for Linux (x86_64)
curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
# unpack it into /tmp/aws
unzip -q -o /tmp/awscliv2.zip -d /tmp
# install it to /usr/local/bin/aws (needs sudo)
sudo /tmp/aws/install --update
# check: it prints aws-cli/2.x.x
aws --version
```

```bash
# add HashiCorp's signing key, so apt trusts their package repository
wget -qO- https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
# add HashiCorp's package repository for your Ubuntu release
echo "deb [signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/hashicorp.list
# install Terraform from it
sudo apt-get update && sudo apt-get install -y terraform
# check: it must print Terraform v1.10 or newer (the scripts refuse an older one)
terraform version
```

You do **not** install SkyPilot: it is inside the API's Docker image (`skypilot[aws]==0.14.1`, pinned; 0.14.0 does not run).

#### C.0.b An AWS account and a login for the AWS CLI

1. **An account.** Create one at <https://aws.amazon.com> (it asks for a credit card). Use an account that is meant for
   this, so the bill and the resources are easy to tell apart.
2. **A user for everyday work, not the root login.** The email you signed up with is the *root* user: keep it for billing.
   In the AWS console, open **IAM → Users → Create user**, give it a name (for example `protops-admin`), choose **Attach
   policies directly** and tick **AdministratorAccess**. The hub creates a network, servers, a database, roles and
   permissions, so the scripts need an admin login; protops does not ship a narrower policy.
3. **An access key for that user.** Open the user, **Security credentials → Create access key → Command Line Interface
   (CLI)**. Copy the *Access key ID* and the *Secret access key*: the secret is shown only once.
4. **Give the key to the AWS CLI** and check it:

```bash
# store the key in ~/.aws/credentials, it asks 4 questions: paste the key id, paste the secret, region: press Enter (C.0.c sets it), output: press Enter
aws configure
# ask AWS who you are: it prints your 12-digit account id and arn:aws:iam::<account>:user/protops-admin. Is it the account you mean to spend in?
aws sts get-caller-identity
```

If your organisation uses SSO instead of access keys, `aws configure sso` then `export AWS_PROFILE=<the profile name>` works
the same way: every script uses whatever login `aws sts get-caller-identity` shows.

#### C.0.c Choose the region

A **region** is the AWS data centre area your hub lives in (for example `us-east-2` = Ohio). Every script stops with
"which AWS region?" until you say one, because nothing is guessed: not from `~/.aws/config`, not from `AWS_DEFAULT_REGION`,
not from an earlier hub.

```bash
# set the region for this terminal, every cloud script and every aws command below reads it
export AWS_REGION=us-east-2
# optional: keep it for every new terminal
echo 'export AWS_REGION=us-east-2' >> ~/.bashrc
```

Instead of the variable you can add `--region us-east-2` to `apply.sh`, `destroy.sh`, `allow-my-ip.sh` and `host.sh` (the flag
wins). **Use the same region every time for one hub:** `destroy.sh` refuses a different region than the one the hub was
created in (recorded in `infra/aws/backend.hcl`), since destroying in the wrong region removes nothing while the hub keeps
billing. Pick a region close to you that has `g4dn` (T4) instances; this guide uses `us-east-2`.

#### C.0.d Ask AWS for GPU quota (do it today)

AWS limits how many GPU vCPUs an account may run, per region. A **new account has 4 vCPUs of on-demand and 0 of spot** for
GPU instances (measured): enough for **one** `g4dn.xlarge` (one T4, 4 vCPUs) and no `--spot`. A run that asks for
more fails when it rents, after it was submitted. Raising the limit is a **request that AWS reviews**: small on-demand
increases are often approved in hours, bigger ones and spot can take **days**, and a brand-new account with no billing
history may be asked for details or refused. Send it now and continue with C.1; the one-T4 first run (C.3) works while you wait.
A request is free, and each one is for one region and one quota.

| You want | Ask for (vCPUs) | Quota (Service Quotas > EC2) | Quota code |
|---|---|---|---|
| 1 T4 VM (works on a new account) | 4 on-demand | *Running On-Demand G and VT instances* | `L-DB2E81BA` |
| 2-4 T4 VMs at once | 8-16 on-demand | the same | `L-DB2E81BA` |
| `--spot` (cheaper VMs that AWS may take back) | 4 per VM | *All G and VT Spot Instance Requests* | `L-3819A6DF` |

```bash
# how many on-demand GPU vCPUs you may run now (4 = one T4 VM)
aws service-quotas get-service-quota --service-code ec2 --quota-code L-DB2E81BA --region $AWS_REGION --query Quota.Value
# how many spot GPU vCPUs you may run now (0 = --spot is not possible yet)
aws service-quotas get-service-quota --service-code ec2 --quota-code L-3819A6DF --region $AWS_REGION --query Quota.Value
# ask for 16 on-demand vCPUs (4 T4 VMs at once), the console's "Request increase at account level" button does the same
aws service-quotas request-service-quota-increase --service-code ec2 --quota-code L-DB2E81BA --desired-value 16 --region $AWS_REGION
# follow the request: PENDING, then APPROVED or DENIED
aws service-quotas list-requested-service-quota-change-history-by-quota --service-code ec2 --quota-code L-DB2E81BA --region $AWS_REGION --query 'RequestedQuotas[].[Status,DesiredValue]' --output text
```

#### C.0.e Spot GPUs: what they cost, how to wait for one, and the deadline

**Spot** is spare AWS capacity at a big discount that AWS may take back. Three things decide whether and how a spot start works:

| Question | Answer |
|---|---|
| *What do I pay?* | The **going rate** of that instance type in the zone SkyPilot picks, not a bid. It changes slowly (hours or days) and **AWS never charges more than the on-demand price**, so the worst case is the on-demand price. You cannot set a lower ceiling: SkyPilot does not expose a max price. |
| *Will I get a VM?* | Only if AWS has free spot capacity **and** your spot vCPU quota (`L-3819A6DF`, C.0.d) allows it. A new account has **0**: then no spot VM is ever possible, and a start *waits for ever without an error* (SkyPilot reads it as "no capacity"). |
| *What does waiting cost?* | No GPU is rented while it waits, but SkyPilot's **jobs controller VM** (a small `c6i.large`, about **$0.08/h**) runs for as long as the job waits. That is why every wait has a deadline. |

**See the price and your quota first** (rents nothing; the API host reads them from AWS):

```bash
protops runner start --run RUN-7 --spot --dry-run                    # current spot $/h per zone, the on-demand price, your spot quota
protops runner start --run RUN-7 --spot --dry-run --max-lifetime 4h  # …and what one VM for 4h would cost at today's rates
```
```text
spot g4dn.xlarge in us-east-1: the going rate now, per zone (SkyPilot picks the zone)
  us-east-1a     $0.1578/h   70% below on-demand
  us-east-1c     $0.2630/h   50% below on-demand
on-demand (us-east-1 list price): $0.526/h. You never pay more than that; the rate can move while you run.
spot vCPU quota: 0 · this run needs 4 → TOO LOW: the start would wait for ever, request an increase (L-3819A6DF, docs/setup.md C.0)
```
That output is an example, not a measurement. The preview covers one T4, A10G or L4 per VM, in the region of
`PROTOPS_SKY_INFRA` (else `AWS_REGION`). The same numbers by hand: `aws ec2 describe-spot-price-history --instance-types g4dn.xlarge
--product-descriptions "Linux/UNIX" --region $AWS_REGION`, or `sky show-gpus T4 --infra aws` (SkyPilot's own catalog, which can lag).

**Start a run on spot when capacity exists** (the run is `submit`ted as usual, which costs nothing):

```bash
protops runner start --run RUN-7 --spot                       # waits up to PROTOPS_SKY_START_TIMEOUT (30m), then gives up and stops the job
protops runner start --run RUN-7 --spot --spot-wait 12h       # waits up to 12h for capacity, starts by itself when it comes
protops run status RUN-7                                      # "spot: waiting for spot capacity until 23:40 …" while it waits
protops run cancel RUN-7                                      # give up now: the job and its controller VM are stopped
```

```text
 runner start --spot --spot-wait 12h
   ├─ API: records the deadline on the run (runs.spot_wait_until), starts a SkyPilot managed job
   │     SkyPilot retries the launch for ever (60 s apart): job STARTING, no GPU, controller VM billing ~$0.08/h
   │        capacity appears ─► VM boots ─► the runner registers ─► the deadline is cleared ─► the run goes on as any run
   │        deadline passes  ─► the NEXT request that touches the run (status, launch poll, start) cancels the job
   └─ the runner is also told --start-by <deadline>: capacity that arrives after it makes the runner exit at once
```
The **API owns the deadline**, not your terminal: close the laptop and the wait still ends on time. There is no always-on
scheduler in v1, so an overdue wait is cancelled by the next request that touches the run; `protops run status RUN-7` does it
(and says so). Until then it costs the controller's $0.08/h and nothing more. If the terminal was closed and nothing touches
the run, look and clean up by hand: `protops run status RUN-7` or `protops run cancel RUN-7`.

*Unverified on a real account:* the spot quota of 0 is the likely failure (see the troubleshooting table); SkyPilot's retry-for-ever
and the `STARTING` state are read from its 0.14.1 source, not observed; prices above are an example. Not built: a fallback to on-demand
after a timeout, a max price, other clouds (the preview is AWS only: Azure and GCP price differently, GCP spot has a fixed discount).

### C.1 Create the hub (once, admin)

One person, the admin, does this once per hub. Creating the database alone takes about 5 minutes.
**Billing starts here.** Run everything from the repo folder, in a terminal where C.0.c's `AWS_REGION` is set. The defaults are fine; to set a name for the API or a bill alarm, see the options below and [C.9](#c9-everything-you-can-set-reference).

**What `apply.sh` does.** One script builds the whole AWS side: network, database, file bucket, image registry, permissions,
and the **API host** (a small server that runs the protops API). Nothing is installed by hand.

**Which code the API runs.** The API host does not clone GitHub. `apply.sh` builds the image **from this checkout, at its
current commit**, and pushes it to your AWS registry; the host pulls it from there. So the cloud runs exactly the code you
have right now, and:

- **commit everything first** (the script refuses a checkout with uncommitted changes);
- **push the commit too** (`git push`) so that GitHub and the cloud agree and teammates can reproduce what runs. The script
  does not need the push, but a commit that exists only on your laptop is hard to trace later.

**Before you start**, one thing `apply.sh` needs:

```bash
# the image apply.sh pushes is named after the current commit, so the checkout must be clean: no output = clean (otherwise commit or stash)
git status --porcelain
```

**Then create the hub:**

```bash
# optional: print what the script would do, without calling AWS
DRY_RUN=1 protops up --aws
# create the hub, BUDGET_EMAIL=... in front applies to this one command and creates an AWS bill alarm that emails you (strongly advised)
BUDGET_EMAIL=you@example.com protops up --aws
```

`apply.sh` asks before it creates anything (twice: the state bucket in step 2, the plan in step 5) and you can re-run it at any
time: it resumes where it stopped. What it does, in order:

```
 1 account + region   prints the AWS account you are logged in to and the region you set (C.0.b, C.0.c)
 2 state bucket       creates s3://protops-tfstate-<account>-<region> (asks first; cents/month) = Terraform's own memory of
                      what it built; writes infra/aws/backend.hcl (git-ignored) pointing at it; terraform init
 3 allow-list         writes your public IP to infra/aws/allowed_cidrs.auto.tfvars.json: the only outside address allowed to
                      reach the DB with psql and to ssh the GPU VMs (never 0.0.0.0/0). The API host reaches the DB by itself
 4 terraform plan     lists what it would create (about 70 resources) and changes nothing
 5 terraform apply    asks "apply this plan?". Creates, in this order: network, bucket, registry, IAM, settings in SSM,
                      THEN the database (RDS, last: it takes ~5 min and bills, so any earlier failure stops before it exists),
                      THEN the API host + its fixed public IP.   ~ $1.50/day from here until destroy.sh
 6 protops_aws.env + images   writes protops_aws.env (below); builds the API/runner image from THIS checkout and pushes it to the
                      registry (ECR) as :latest; prints the API's address (model images are yours to push, C.2.1)
```

**What you should see at the end:** a line `NEXT 1: nothing to do for DNS: the API is at https://<ip-with-dashes>.sslip.io`.
Its `NEXT 2` (push a model image, then `smoke.sh`) is C.2.1 and C.4: `smoke.sh` needs more quota on a new account. The API host then needs a few more minutes to boot, set up the database and start the API by itself; C.2 checks that it answers.
If `apply.sh` stopped before step 6, no API image is in the registry and the host waits for it (up to 20 minutes): re-run
`apply.sh`, or push the image with `scripts/cloud/restart_api.sh aws --env protops_aws.env`.

**`protops_aws.env`: the hub's address card.** Once Terraform has built the infrastructure, it knows the details of what it
made: the API's address, the API key it generated, the registry, the region. Step 6 copies the four details your terminal
needs into one file, `protops_aws.env`, in the repo folder. In short: **`protops_aws.env` = Terraform's output about your hub**,
saved where the `protops` CLI can read it (C.2 loads it into each terminal). It is readable only by you (mode 600) and
git-ignored, because it contains the API key. Lost or stale (for example after a rebuild)? `scripts/cloud/env.sh aws` reads
the outputs again and rewrites it; nothing is lost, because the source of truth is Terraform's state.

```
 terraform apply ──► outputs (api_url, api_key, registry, region) ──► env.sh ──► protops_aws.env ──► C.2: loaded into your terminal
```

```text
# protops cloud hub (2026-10-25T08:59:28Z); written by scripts/cloud/env.sh. Contains the API key: do not commit.
PROTOPS_API_URL=https://18-225-16-35.sslip.io
PROTOPS_API_KEY=<40 random letters and digits>
PROTOPS_REGISTRY=123456789012.dkr.ecr.us-east-2.amazonaws.com   # 123456789012 is a placeholder: your own AWS account id
AWS_REGION=us-east-2
```

| Setting | Value and where it comes from | Used by |
|---|---|---|
| `PROTOPS_API_URL` | `https://` + the API's name: your `API_DOMAIN`, or `<elastic-ip-with-dashes>.sslip.io` (Terraform output `api_url`) | every `protops` command; the rented GPU VMs call it too |
| `PROTOPS_API_KEY` | a random password Terraform generated (output `api_key`); the API host reads the same value from SSM. **One shared key for all users** in v1; a re-created hub gets a new one | the CLI sends it with every request |
| `PROTOPS_REGISTRY` | your private Docker registry in this account and region (output `registry`) | `protops images push`, and the API when it rents a VM |
| `AWS_REGION` | the hub's region | the scripts and `aws` commands you run from this file |

> [!WARNING]
> **This file is the key to your cloud.** Whoever has `protops_aws.env` can use the hub: submit runs, start GPU machines
> (which cost money) and read the results. It is the only thing a teammate needs to work with it. Treat it like a
> password: send it privately, never commit it, never paste it in a chat or a ticket.

What it does *not* contain: no database address, no storage credential, no AWS access key. So it cannot reach your
database or your AWS account directly, only the hub's API.

**Who needs what.** A teammate who only runs jobs needs `protops_aws.env` and the `protops` alias from C.0, and nothing else.
Only people who push images need an AWS login: add them to the `protops-image-pushers` group Terraform created (IAM → User
groups), which may push images and nothing else.

**Another admin machine later:** `scripts/cloud/allow-my-ip.sh` adds its public IP to step 3's allow-list (free).

**One deliberate exception in the network rules:** port 22 of the GPU VMs is open to the internet (`vm_ssh_cidrs`), because
SkyPilot reaches its VMs from a controller whose address changes; the VMs accept only SkyPilot's generated key. A trade-off
made on purpose; narrow it in `infra/aws/terraform.tfvars` if you pin the controller.

### C.2 Connect your terminal (once)

> [!NOTE]
> **Not the admin?** You have no `protops_aws.env` yet: get a copy of it from the admin (privately, it is the key to the cloud, see
> C.1), and put it in the repo folder. The admin already has it from C.1.

`apply.sh` ends by offering this (`connect this terminal to the hub now? [y/N]`); answer `y` and it runs the command below for you. If the hub is
not up yet (it takes a few minutes after the apply) the login says so and prints the command to run later. The file is named after the
cloud service, `protops_<service>.env` (today only `protops_aws.env`), so a second cloud would get its own file.

```bash
# read the hub's address, key and registry from protops_aws.env, check the hub answers and takes the key, and remember them for every new terminal
protops login --from protops_aws.env
# check: the API, whether it answers, that it takes your key, and whether it runs the code you have checked out
protops whoami
```

`protops whoami` replaces the three checks of the old guide and tells you *where* a problem is: `can't reach` is the network or the
host (still booting? C.5), `refused` is the key, and `the API runs <commit>, this checkout is <commit>` means the hub runs older code
than your checkout: ship it with `scripts/cloud/restart_api.sh aws --env protops_aws.env` (C.3.2) before relying on a new feature.

`protops_aws.env` stays the admin's record of the hub; `login` copies what the CLI needs (the address, the key, the registry and the
region) to `~/.config/protops/env`. The `aws` and `docker` commands below read `AWS_REGION` and `PROTOPS_REGISTRY` from your terminal,
so in a terminal where you run them, load the file as well (`set -a; source protops_aws.env; set +a`, see the [appendix](#appendix-shell-idioms-used-on-this-page)).

### C.2.1 Put a model image in ECR (once per model)

A rented GPU VM downloads the model's Docker image from your private registry, **ECR** (Amazon's Docker registry), so the
image must be there before a run can use it. `apply.sh` pushed only the runner image; **you** push each model image.
Do the two steps below for every model (`esm_if`, `esm2`, your own); the first time, use the mock model, a fake with no ML that makes C.3's first run cheap, whose folder under
`models/` is `mock_model` and whose registry name is `mock-model`. You need the AWS login of C.0 and a terminal with `AWS_REGION` set.

```bash
# 1. build the image locally as protops-model-mock-model:latest
protops build mock_model
# 2. push it: protops logs docker in to your ECR with your AWS login (a 12-hour password, nothing for you to run), then pushes the image
#    tagged with this checkout's commit and with latest
protops images push mock-model       # the last line says what to type: submit with: protops run submit --model mock-model …
# a push takes minutes: a line `pushing mock-model (this can take minutes)....` grows one dot every 2 s, so you know it is not stuck
```

Check that it arrived, and which git commit it is:

```bash
# one line per pushed image: its tags (the 12-char commit and latest), push time and digest
aws ecr describe-images --region $AWS_REGION --repository-name protops-model-mock-model --query 'imageDetails[].[imageTags,imagePushedAt,imageDigest]' --output text
# the commit this checkout is at now (the tag `protops images push` just used)
git rev-parse --short=12 HEAD
# the commit a local image was built from, and whether the checkout was dirty ("true") when it was built
docker inspect protops-model-mock-model:latest --format '{{ index .Config.Labels "org.opencontainers.image.revision" }} dirty={{ index .Config.Labels "protops.build.dirty" }}'
```

The ECR tag is the commit this checkout was at when you pushed; the label is the commit the image was built from. They match when you
build and push from the same clean checkout.

What the push does and why:
- **The repository must exist first.** ECR does not create one on push, and the CLI does not either: the list of
  repositories lives in Terraform, so the hub stays described in one place. `protops up --aws` writes that list for you
  (git-ignored `infra/aws/ecr_repositories.auto.tfvars.json`): `protops` plus one `protops-model-<name>` per folder in `models/`.
  If the push says `has no repository` (you added a model after the hub was built), run `protops up --aws` again — the plan
  must show exactly one repository to add — then push again.
- **The login.** `protops images push` asks AWS for the 12-hour docker password itself (what `aws ecr get-login-password | docker login`
  does by hand), so there is nothing to repeat. If you have no AWS credentials in this terminal it falls back to the `docker login` you already have,
  and a push that says `denied` or `no basic auth credentials` means neither works: check `aws sts get-caller-identity`.
- **The push** tags the image with this checkout's commit and moves `latest` to it, so the checkout must be clean (commit
  or stash first).
- **Naming the model in a run.** `--model mock-model` means the newest push (`latest`); `--model mock-model:<12-char commit>` a
  specific push; `--model mock-model@sha256:<64 hex>` an exact image. The API looks the image up in ECR: `run submit` warns when it
  is missing, and `runner start` refuses (nothing is rented) until you push it. At start the API pins the run to the exact digest
  it found and the commit it was built from; the `pinned:` and `image:` lines of `protops run status RUN-n` tell you what ran, even if `latest` moves later.
- **Size and cost.** A real model image is often several GB: the first push takes minutes. ECR charges about $0.10 per
  GB-month and keeps the last 20 images of a repository (`ecr_keep_images`).
- Another registry (GHCR, Docker Hub) works with `protops images push <name> --to ghcr.io/you`, but the GPU VMs then need
  credentials to pull from it, which this guide does not cover.

### C.3 Your first run on the cloud

The run that works on a new account (4 on-demand GPU vCPUs, no spot): one shard on one T4 VM. Use the terminal from C.2
(connected) and C.2.1 (the model pushed).

```bash
# queue a run: score the 12 demo sequences with the mock model on a T4, nothing is rented yet, it prints the run's handle, RUN-n
protops run submit --model mock-model --task score --sequences tests/fixtures/example_12.fasta --gpu T4 --shards 1
# rent 1 GPU VM for it and wait until its runner registers (4-6 min, it prints RNR-n started), the VM stops itself after 1 h at most
protops runner start --run RUN-1 --n-parallel 1 --max-lifetime 1h
# the runners working on the run, once the VM registered
protops runners list --run RUN-1 --alive
# the run's state: queued, running, succeeded or failed
protops run status RUN-1
# download the scores as CSV: 12 rows and a header
protops run result RUN-1 --format csv
# any time: cancel the run AND every VM rented for it (this stops the spending)
protops run cancel RUN-1
```

Replace `RUN-1` with the handle `run submit` printed. You can close the laptop once `runner start` returned: the VM keeps
working and stops itself at `--max-lifetime`. A start that asks for more than `max_nodes` VMs is refused (HTTP 409) and rents
nothing. The dashboard at `$PROTOPS_API_URL/` shows this month's estimated spend and the rented hosts.

**What to expect (measured on a new account, us-east-2, mock model, 1 shard).** `runner start` first creates
SkyPilot's small **jobs controller** VM (`c6i.large`, if none exists), which rents the T4 about 1-2 minutes later; the T4
boots, pulls the images, its runner registers, and only then does `runner start` print `RNR-n started (skypilot, …)` and
return: **4 to 6 minutes** in all. The 12 sequences score in seconds and the T4 terminates itself. The whole run costs
**a few cents**; the controller deletes itself after 10 idle minutes. A second run while the first T4 is still shutting
down waits about a minute for the quota; that is normal.

**No GPU needed: a CPU run.** Leave `--gpu` out and the API rents a plain CPU VM instead of a GPU one: no GPU quota, no waiting for
AWS, and a lower price than any GPU VM. It suits the mock model, CPU models (ESM-IF on CPU) and checking your setup before you pay for a GPU.
The VM is at least **4 vCPUs and 8 GB** (`PROTOPS_SKY_CPUS` and `PROTOPS_SKY_MEMORY` on the API change that; the hub's guards count it at
about $0.40/h, a worst-case estimate and not the price). Everything else is the same:

```bash
# queue a run without --gpu, then rent one CPU VM for it (the same 4-6 minutes: the controller, the VM, the image pull)
protops run submit --model mock-model --task score --sequences tests/fixtures/example_12.fasta --shards 1
protops runner start --run RUN-2 --n-parallel 1 --max-lifetime 1h
```

*Unverified:* the CPU path is covered by unit tests with a fake SkyPilot; I have not rented a CPU VM on a real account.

**Scaling up**, once AWS raised your quota (C.0.d): `--shards 4` on `submit` and `--n-parallel 2` on `runner start`; add
`--spot` to `runner start` for cheaper VMs that AWS may take back (needs spot quota; see [C.0.e](#c0e-spot-gpus-what-they-cost-how-to-wait-for-one-and-the-deadline)
for the price preview and `--spot-wait`). `example_12.fasta` has 12 sequences,
so 4 shards all get work.

### C.3.0 See what is in the hub's S3 bucket

`protops whoami` prints the bucket as `storage:  s3://protops-storage-<account>`. To look inside (read-only, with your own AWS credentials):

```bash
scripts/cloud/s3.sh --region us-east-2 ls              # the top of the bucket (folders and files, with sizes)
scripts/cloud/s3.sh du                                 # how much is stored (≈ $0.023 per GB-month)
scripts/cloud/s3.sh get structures ./s3-copy           # download a folder or file to open locally
```

It finds the bucket by itself (Terraform's output, or `--bucket NAME`).

### C.3.1 When a run seems stuck: look inside the API host

The API host has no ssh. `scripts/cloud/host.sh '<command>'` runs one command on it over AWS SSM and prints the result.
Times in its output are UTC (marked `Z`). SkyPilot's `SUCCEEDED` only says the runner exited cleanly; a runner whose model
image is missing also exits cleanly after failing every shard, so `protops run status RUN-n` is always the truth.

```bash
# SkyPilot's view of the jobs: PENDING (waiting for quota or a retry), STARTING (VM being set up), RUNNING, FAILED, SUCCEEDED
scripts/cloud/host.sh 'docker exec protops-api sky jobs queue'
# what the VM said for job 3 (the id from the queue), long, read the end, the first place to look after FAILED
scripts/cloud/host.sh 'docker exec protops-api sky jobs logs 3 --no-follow'
# the last 40 lines of the API's own log
scripts/cloud/host.sh 'docker logs --tail 40 protops-api'
# the instance types running now in the region: when idle only t3.medium (the API host), anything else is billing
aws ec2 describe-instances --region $AWS_REGION --filters Name=instance-state-name,Values=pending,running --query 'Reservations[].Instances[].InstanceType' --output text
```

On a healthy idle hub the last command shows only the API host: the T4 ends with its job and the controller deletes itself
after 10 idle minutes. Anything else after a while is a leftover: `protops run cancel RUN-n`, or cancel every SkyPilot job with
`scripts/cloud/host.sh 'docker exec protops-api sky jobs cancel -a -y'`.

### C.3.2 After you `git pull` a change to protops

The hub runs the image `apply.sh` pushed, so code changes reach the cloud only when you ship them:

```bash
# the image is tagged by commit: no output = clean, ready to ship
git status --porcelain
# build the API/runner image from this checkout, push it, point :latest at it, the host pulls it and restarts the API (~5 min, nothing rented)
scripts/cloud/restart_api.sh aws --env protops_aws.env
# only when infra/aws/ changed (IAM, network rules, settings): apply the Terraform change, it also pushes the image
protops up --aws
```

`restart_api.sh` also re-reads the hub's settings from SSM; a Terraform change to a setting needs `apply.sh` first, then
`restart_api.sh`. The rented VMs pull the same `:latest` the API runs (`PROTOPS_IMAGE`), so one shipped image updates both.

### C.4 Check it works, optional (cents)

C.3 is already a check. This one also kills a VM mid-run on purpose, and needs more quota than a new account has.

```bash
# a 6-item mock run on 2 spot T4s, one VM is terminated mid-run on purpose and the run must still finish, every score once
scripts/cloud/smoke.sh aws --env protops_aws.env
```

It cancels what it started on exit, even on failure, and prints a rough cost line; confirm the real cost in Cost Explorer
(tag `project=protops`). **Not run yet:** it needs 8 vCPUs of spot quota (a new account has 0) and its reclaim step is a
guess.

### C.5 When something refuses

| Message | Fix |
|---|---|
| `can't reach the API at https://…` | the name does not point at the host yet (C.8; check with `dig +short <API_DOMAIN>`: it must print the Elastic IP) or the API host is still booting (give it a few minutes); `terraform -chdir=infra/aws output api_url` |
| `Error acquiring the state lock` | another `terraform` is running (`pgrep -a terraform`), or a killed one left the lock. Only if none runs: `terraform -chdir=infra/aws force-unlock -force <ID from the error>` |
| `the API … refused (401/403)` | the key is missing or stale (a re-created hub has a new one): `protops login --from protops_aws.env` (C.2) |
| `no API to talk to` | this terminal was never connected: C.2 |
| `--n-parallel 8 asks for 8 VMs; PROTOPS_MAX_NODES allows 4` | start fewer, or raise `max_nodes` in Terraform on purpose |
| `the hub is already starting its limit of runners, waiting …` / `the API … stayed busy for 15 min` | normal when you start many runs at once: the API starts `max_concurrent_starts` (3) runners at a time and the rest wait. Start fewer at a time, or try again later |
| `run submit` prints `WARNING: … is not in the registry` | the model was not pushed yet (or the name is misspelt). The run is queued anyway; push it (C.2.1) before `runner start`, which refuses until the image is there |
| `protops images push` says `repository … does not exist` | its ECR repository does not exist yet: run `protops up --aws` again (C.2.1) |
| `protops images push` says `no basic auth credentials` / `denied` | protops could not log in to ECR with your AWS credentials: `aws sts get-caller-identity` must show the hub's account (C.0.b), then push again |
| `protops images push` says `this checkout has uncommitted changes` | commit or stash first (the pushed tag names a commit); `apply.sh` hits this too in its last step |
| `runner start` → `503 … SkyPilot refused the job … Failed to retrieve AWS regions … ec2:DescribeRegions` | the API host role lacks a read-only EC2 call SkyPilot makes. Fixed in `infra/aws/iam.tf` (shared `launch_gpu_vms`); `scripts/cloud/apply.sh aws` applies it. A new `AccessDenied` for another action: add that action there (never `ec2:*`) and apply again |
| `runner start` → `503 … SkyPilot refused the job … rsync is required for provisioning` | the API image has no `rsync`/`ssh` (the slim base image has none). Fixed in the `Dockerfile`; ship it with `scripts/cloud/restart_api.sh aws --env protops_aws.env` |
| `restart_api.sh` → `InvalidInstanceId … Instances not in a valid state` | the API host is not registered with SSM: its role needs `AmazonSSMManagedInstanceCore` (in `iam.tf`; run `scripts/cloud/apply.sh aws`, then give the agent 1-2 minutes: `aws ssm describe-instance-information`) |
| `runner start` hangs, then `The read operation timed out`; SkyPilot says `Connection refused 127.0.0.1:…` | the API host ran out of memory (SkyPilot starts a local server next to the API): `dmesg \| grep -i oom` on the host. The host is a `t3.medium` (a `t3.small` is too small); `api_instance_type` sets it. The first `runner start` takes several minutes (SkyPilot creates its jobs controller VM); the CLI waits for it (up to 30 min). If a start still seems stuck, `protops run status RUN-n` and `protops runners list --run RUN-n` before starting again |
| `runner start` waits and SkyPilot logs say `Waiting for SSH access` (`/var/lib/protops/home/.sky/api_server/request_logs/` on the host, or `sky jobs logs --controller <id> --no-follow` in the container) | the VM group refuses port 22 from where SkyPilot connects. SkyPilot uses a VM's **public** IP (from the API host to the jobs controller, from the controller to the GPU VMs), and AWS ignores a rule that names a security group for public-IP traffic. Port 22 of the VM group is open by `vm_ssh_cidrs` (default `0.0.0.0/0`, like SkyPilot's own group; VMs accept only SkyPilot's generated key; **a security trade-off chosen on purpose**: narrow it, or move to private IPs + a NAT gateway, ≈ $32/month). Test from the host: `bash -c "</dev/tcp/<vm public ip>/22"` |
| `runner start` ends with `The read operation timed out` right after the job was accepted (`sky jobs queue` on the host shows it `STARTING`) | the status poll tried to read the job's logs, which SkyPilot only gives once the job runs; it waited for them (fixed: a job that has not started reports its status instead). The job itself is fine: `protops run status RUN-n` |
| a SkyPilot job stays `PENDING` for ever (`sky jobs queue` on the host); the controller log says `SkyPilot API server process exited unexpectedly` / `FastAPI.__init__() got an unexpected keyword argument 'prefix'` | SkyPilot 0.14.0 does not run on the FastAPI the jobs controller VM installs. The image pins 0.14.1; ship it with `scripts/cloud/restart_api.sh aws --env protops_aws.env`, then `protops runners stop RNR-n` or `run cancel` the stuck run and start again. To read the controller log: `sky jobs logs --controller <id> --no-follow` inside the `protops-api` container |
| `VcpuLimitExceeded` in the controller log; a new run's job `FAILED` while an older one is `PENDING`/relaunching | an earlier job of a run that was cancelled **before** this fix is still alive and holds the GPU quota (a T4 VM is 4 vCPUs; the on-demand limit of a new account is 4). `protops run cancel RUN-n` now stops every SkyPilot job of the run and prints `stopped N rented job(s)`; for an older orphan: `sky jobs queue -a` then `sky jobs cancel -a -y` in the `protops-api` container, and `aws ec2 describe-instances` to see that nothing is left |
| a job goes `RUNNING` then `FAILED` within a minute; its log (`sky jobs logs <id> --no-follow` in the `protops-api` container) says `aws: command not found` (or another command of the VM script) | the VM image SkyPilot picks has Docker and GPU drivers but no AWS CLI. The VM script installs it before the ECR login. For any other failing line, the same log shows it: fix `node_script` in `src/protops_launchers/skypilot.py` |
| the job log says `pull access denied for protops, repository does not exist` | the VM was told to pull a bare `protops`. The API container has no git checkout to name its commit, so the hub states the runner image itself: `PROTOPS_IMAGE` in `settings.tf` (`<registry>/protops:latest`, the image the API host runs) |
| the shard fails with `<image> isn't on <host> and its registry doesn't have it` although the image IS in ECR | the runner container pulls the model through the VM's Docker socket but with its own Docker client config, which has no ECR login. The VM script's login (`/home/ubuntu/.docker`) is mounted into the runner read-only (`RunnerContainer.docker_config`) |
| `runner start` → `409 … is not in the registry` | the image named by the run is not in ECR (never pushed, or older than the last 20 and expired). Nothing was rented. Push it (C.2.1), then `runner start` again; a run pinned to a digest that expired needs a new `run submit` |
| `runner start` → `503 … the skypilot launcher needs SkyPilot` | the API's image is too old (no SkyPilot in it). Ship the current one without replacing the host: `scripts/cloud/restart_api.sh aws --env protops_aws.env` (pushes the image, then the host pulls it and restarts the API over SSM) |
| `runner run` → `RUN-1 needs 1 GPU(s) (T4); this machine has 0` | you ran the runner on your laptop. In the cloud you never run `runner run` yourself: `protops runner start --run RUN-1 --n-parallel N` asks the API to rent the VMs, and they run it |
| a start fails with a `VcpuLimitExceeded` / `MaxSpotInstanceCountExceeded` message | the account has no quota for that GPU family. **Request it in advance (C.0.d): AWS reviews the request, which takes hours to days.** A new account has **0 spot** G/VT vCPUs (check: `aws service-quotas get-service-quota --service-code ec2 --quota-code L-3819A6DF --region $AWS_REGION`); drop `--spot` to use the on-demand quota (`L-DB2E81BA`, 4 vCPUs = one T4 VM) or request an increase (free, hours to days) |
| `runner start --spot` waits and nothing starts, no error | no spot capacity, or **your spot quota is 0** (`protops runner start --run RUN-n --spot --dry-run` prints the quota). Nothing is rented while it waits, the controller VM bills about $0.08/h. Give up with `protops run cancel RUN-n`, request spot quota (C.0.d), or use a `--spot-wait` deadline (C.0.e) |
| a start refused for the monthly budget | `monthly_budget_usd` reached; raise it on purpose, or wait for next month |
| the VM never registers / the start times out | the GPU quota of C.0, a missing image in ECR (`protops images push runner`), or the SkyPilot open question above |
| `apply.sh` deployed to the wrong region | `AWS_REGION` pointed at another region (C.0.c); `destroy.sh` it with the same wrong region, then redo |

### C.6 Tear it all down

`protops down` will not do this for you (it only prints where to stop things safely): removing the hub deletes its database and bucket, so it is a script you run on purpose.

```bash
# remove the hub, it asks first, then: cancels SkyPilot jobs, waits for the GPU VMs to go, deletes SkyPilot's controller,
# empties the bucket, runs terraform destroy, and lists anything tagged project=protops that is still there
protops infra destroy aws   # runs scripts/cloud/destroy.sh
# the same, and also delete Terraform's state bucket (its memory of what exists): only when you are done for good
protops infra destroy aws --state
# afterwards: nothing should be running in the region (empty output)
aws ec2 describe-instances --region $AWS_REGION --filters Name=instance-state-name,Values=pending,running --query 'Reservations[].Instances[].InstanceId' --output text
```

The script works in the hub's region: `AWS_REGION` if set, otherwise the one in `infra/aws/backend.hcl`. If you set a
different `AWS_REGION` it stops and says so.

**It deletes the database and every object in the bucket** (run data, reports, logs). It keeps a final database snapshot
`protops-final` (cents a month; `aws rds delete-db-snapshot --db-snapshot-identifier protops-final` removes it) and the state
bucket unless `--state`. Anything the leftovers check lists is still billing: delete it by hand.

SkyPilot's VMs are not in Terraform's state, so the script removes them first, through the API host, and **stops before
`terraform destroy`** if one is still up after 5 minutes (`SKY_WAIT_S`), printing the instance ids and the
`aws ec2 terminate-instances` line. Do not skip that: destroying the hub around a running VM leaves it billing. If the API
host is already gone, the same AWS check decides.

### C.7 Background: how the pieces fit

Read when you are curious; nothing above needs it.

**Two tools, two jobs.** Knowing which one does what explains every script in this part:

```mermaid
flowchart LR
    %% INPUT
    Admin["👤 Admin (once)<br/>scripts/cloud/apply.sh"]
    User["👤 You (every run)<br/>protops run submit / runner start"]

    %% TERRAFORM: the standing infrastructure
    subgraph TF["🏗️ TERRAFORM builds and owns the standing infrastructure (non-model)"]
        direction TB
        Net["VPC · subnets · security groups"]
        Host["🌐 API host<br/>EC2 + Elastic IP + Caddy (TLS)"]
        Data[("🗄️ RDS Postgres + 📦 S3 bucket")]
        Cfg["🔑 SSM settings · 🔐 IAM roles<br/>☁️ ECR repos · 💰 budget alarm"]
    end

    %% SKYPILOT: the per-run machines
    subgraph SKY["🚀 SKYPILOT rents and removes the GPU machines, per run"]
        direction TB
        Rent["⚙️ SkyPilot<br/>(called by the API)"]
        VMs["🖥️ GPU VMs: runner + model<br/>exist only while a run goes"]
    end

    %% FLOW
    Admin -->|"terraform apply (once)"| TF
    User -->|"HTTPS + API key"| Host
    Host --> Data
    Host -->|"runner start: asks SkyPilot for K VMs"| Rent
    Rent -->|"launches / terminates (EC2)"| VMs
    VMs -->|"HTTPS + run token"| Host
    Cfg -.->|"settings, images, permissions"| Host
    Cfg -.->|"images, permissions"| VMs

    classDef tf fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef sky fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Net,Host,Cfg tf
    class Rent,VMs sky
    class Data data
    class Admin,User client
```

- **Terraform** (`infra/aws/*.tf`, run once by `scripts/cloud/apply.sh`) builds the **standing, non-model infrastructure**: the
  network, the API host with its TLS, the database, the bucket, the settings, the permissions and the image repositories.
  It remembers what it made (its *state*) and can show a plan before changing anything or remove it all (`destroy.sh`).
  It costs about $45/month while it exists, whether or not a run is going.
- **SkyPilot** (a library the API calls when you `runner start`) manages the **GPU VMs**: it finds an instance in your
  account, launches it with the runner, and terminates it when the run is done or `--max-lifetime` passes. Terraform
  never creates a GPU VM; SkyPilot never touches the standing infrastructure. You pay for the VMs only while they exist.

### C.8 The address of the API (optional)

The address of the protops API (it sits on an EC2 instance) is our entry point to the protops AWS hub.

**You can skip this section.** It only matters if you want your own domain name for the API.

**Default behavior (you do nothing).** Leave `API_DOMAIN` unset and `apply.sh` handles the address in three steps:

1. Terraform reserves a fixed public IP for the API host (an AWS "Elastic IP"), say `203.0.113.10`.
2. It builds a name from that IP: `203-0-113-10.sslip.io`. `sslip.io` is a free service that answers any such name with
   the IP inside it, so you create no DNS record and buy nothing.
3. Caddy on the API host gets a free HTTPS certificate for that name (from Let's Encrypt) and renews it by itself.

At the end `apply.sh` prints the address (`https://203-0-113-10.sslip.io`) and writes it into `protops_aws.env` as
`PROTOPS_API_URL`. A certificate can only be issued for a *name*, never a bare IP: that is why the API needs a name at all.

**The catch:** the name comes from the IP, and `destroy.sh` followed by a new `apply.sh` gives a new IP, so a new address.
After a rebuild, run `scripts/cloud/env.sh aws` to refresh `PROTOPS_API_URL` and tell anyone else using the hub.

**Optional: your own domain** (a stable address for a hub you keep; ≈ $3-15/year). Run
`API_DOMAIN=api.yourdomain.com protops up --aws`, and when it asks, add one DNS **A record**
(`api.yourdomain.com` → the IP it prints) at your domain provider. Changing `API_DOMAIN` on an existing hub replaces the
API host (harmless on a new hub: read the plan before you answer yes).

### C.9 Everything you can set (reference)

Nothing here is a surprise later: this is the complete list. **Most people set three things** (the region, optionally a name for
the API, and an email for the bill alarm) and leave the rest alone.

**Decide these first**

| # | Decision | Default if you say nothing | Why it matters |
|---|---|---|---|
| 1 | **The region** you work in | **none: every cloud script stops until you say it** | one hub lives in one region; `destroy.sh` refuses a different one |
| 2 | A **name for the API** (`API_DOMAIN`) | a free `<ip-with-dashes>.sslip.io` name, nothing to buy ([C.8](#c8-the-address-of-the-api-optional)) | changing it later replaces the API host |
| 3 | An **email for the bill alarm** (`BUDGET_EMAIL`) | **no alarm** | the only outside safety net on spending; set it before you rent GPUs |
| 4 | Who may `psql` the database and ssh a GPU VM (`allowed_cidrs`) | your current IP, written for you by `apply.sh` | nobody else is let in; never `0.0.0.0/0` |
| 5 | The **cost guards** (`max_nodes`, `max_lifetime`, `monthly_budget_usd`) | 4 VMs per start, 6 hours, a $50 alarm | a run can never rent more than this in one start |

**Where each kind of setting goes**

```
 on the command or in your shell            infra/aws/terraform.tfvars                    fixed (nothing to set)
 ─────────────────────────────────          ───────────────────────────────────────       ───────────────────────────
 region, API name, budget email,            sizes, guards, who may reach the DB,          engine versions, TLS, ports,
 yes / dry-run / verbose                    image repositories, backups, ssh range        names, how the API starts runners
 read by every script run                   read by every apply (git-ignored file)        see "Fixed" below
```

**A. Set on the command line or in your shell** (the scripts in `scripts/cloud/`). `NAME=value` words go in front of the command and
apply to that one command; `export NAME=value` applies to the whole terminal.

| Setting | How you give it | Default | Used by | What it does |
|---|---|---|---|---|
| **Region** | `export AWS_REGION=us-east-2`, or `--region us-east-2` (the flag wins) | none, required | `apply.sh` `bootstrap.sh` `destroy.sh` `allow-my-ip.sh` `host.sh` (the others read it from `protops_aws.env`) | which AWS region the whole hub is in; see [C.0](#c0-prerequisites-once) |
| **AWS account** | your usual AWS login: `AWS_PROFILE`, `aws configure`, or access-key variables | whatever `aws sts get-caller-identity` says | every script | which account is billed; each script prints the account before it changes anything |
| `API_DOMAIN` | `API_DOMAIN=api.yourdomain.com` in front of `apply.sh` | empty: the sslip.io name | `apply.sh` | the API's DNS name (also the Terraform variable `api_domain`) |
| `BUDGET_EMAIL` | `BUDGET_EMAIL=you@example.com` in front of `apply.sh` | empty: no alarm | `apply.sh` | who the budget alarm emails (also the Terraform variable `budget_email`) |
| `YES` | `YES=1` | unset: scripts ask first | `apply.sh` `bootstrap.sh` `destroy.sh` `allow-my-ip.sh` | answers "y" to every confirmation. Skips your last chance to stop: avoid for `destroy.sh` |
| `DRY_RUN` | `DRY_RUN=1` | off | the cloud scripts | prints what it would do and calls nothing in AWS |
| `VERBOSE` | `VERBOSE=1` | off | every script | also prints every command it runs (`set -x`) |
| `--state` | `destroy.sh aws --state` | off | `destroy.sh` | also deletes Terraform's own state bucket: only when you are done for good |
| CIDR words | `allow-my-ip.sh 203.0.113.7/32 198.51.100.0/24` | your detected IP | `allow-my-ip.sh` | exactly these addresses may reach the DB and ssh the VMs (a second admin machine, the lab box) |
| `SKY_WAIT_S` | `SKY_WAIT_S=600` | 300 (seconds) | `destroy.sh` | how long it waits for the GPU VMs to terminate before it refuses to destroy |
| `SKIP_PUSH` | `SKIP_PUSH=1` | off | `restart_api.sh` | restart the API without building and pushing the image again |
| `ENV_FILE` | `ENV_FILE=/path/protops_aws.env` | `./protops_aws.env` | `env.sh` | where the settings file is written |
| `INFRA` | `INFRA=/path/to/infra/aws` | `infra/aws` | the cloud scripts | which Terraform folder to use (tests; you will not need it) |

**B. Set in `infra/aws/terraform.tfvars`** (a plain file of `name = value` lines; git-ignored; copy
[`terraform.tfvars.example`](../infra/aws/terraform.tfvars.example), which lists all of them). `apply.sh` always passes `region`,
`budget_email` and `api_domain` itself, and those win over the file. "Costs" are rough, one hub, us-east-2 list prices.

| Variable | Default | What it is | Costs / risk | Change it later? |
|---|---|---|---|---|
| `region` | none | the region (A above); do not put it in the file | a hub is one region | a new region is a **new hub**: destroy the old one first |
| `name` | `protops` | prefix of every resource name | **leave it**: the scripts look for `protops-api-host`, the `protops` repository and `protops-final` by these names | no |
| `api_domain` | empty (sslip.io) | the API's DNS name | free (a name you own costs what it costs) | yes, but it **replaces the API host** (new boot, new certificate) |
| `api_instance_type` | `t3.medium` | EC2 size of the API host | about $30/month; `t3.small` ran out of memory when a job was launched | yes (the host is restarted) |
| `db_instance_class` | `db.t4g.micro` | RDS size | about $12/month | yes, unverified: RDS may restart or wait for its maintenance window |
| `db_storage_gb` | `20` | RDS disk, GB | about $2.5/month at 20 GB | can grow, **never shrink** (AWS limit) |
| `db_backup_days` | `7` | days of automatic RDS backups; `0` turns them off | small | yes |
| `db_deletion_protection` | `false` | refuse to delete the DB until turned off | none; `destroy.sh` fails while it is on | yes |
| `db_skip_final_snapshot` | `false` | `false`: destroy leaves a snapshot `protops-final`; `true`: nothing is left | the snapshot is cents a month until deleted | yes, **before** you destroy |
| `force_destroy_storage` | `false` | let `terraform destroy` empty the bucket (run data is lost) | data loss | yes; `destroy.sh` empties the bucket itself after you confirm |
| `ecr_repositories` | `protops`, `protops-model-mock-model`, `protops-model-esm-if`, `protops-model-esm2` | image repositories to create; `protops images push <model>` needs its repository to exist | each repo is free; images cost about $0.10/GB-month | set by `protops up --aws` from `models/*` (the file overrides `terraform.tfvars`); re-run it after adding a model |
| `ecr_keep_images` | `20` | images kept per repository, older ones expire (each push uses about 3) | storage | yes |
| `monthly_budget_usd` | `50` | the alarm emails at 80% actual and 100% forecast of this amount (the whole account's bill); also the budget the API guards against | an alarm, not a limit | yes |
| `budget_email` | empty | who the alarm emails; empty means no alarm (A above) | none | yes |
| `max_nodes` | `4` | most VMs one `runner start` may rent | caps spend per start | yes |
| `max_lifetime` | `6h` | longest a rented VM's runner lives | caps spend per VM | yes |
| `max_concurrent_starts` | `3` | runner starts the API handles at once; more get HTTP 429 and `protops` waits its turn (up to 15 min) | protects the API host's threads, not your bill | yes: raise it only with a bigger API host (`api_instance_type`) |
| `allowed_cidrs` | empty, then written by `allow-my-ip.sh` | who may `psql` the DB and ssh a VM | a wider list is a wider door; `0.0.0.0/0` is refused | yes: run `allow-my-ip.sh`, do not edit `allowed_cidrs.auto.tfvars.json` by hand |
| `vm_ssh_cidrs` | `0.0.0.0/0` | who may reach port 22 of the VMs SkyPilot rents | open on purpose (see [C.0](#c0-prerequisites-once)); the VMs accept only SkyPilot's generated key | yes: narrow it if you pin the controller |
| `vpc_cidr` | `10.42.0.0/16` | the private address range of the hub | none | only on a new hub |

**Fixed: not settable, so you do not have to think about it.** The hub always uses: Postgres 16 with TLS required, an encrypted
and private bucket, a Caddy server with a Let's Encrypt certificate on port 443 (only 443 and 80 are open to the internet), a
fixed public IP, the SkyPilot launcher with GPU VMs rented per run, one shared API key that Terraform generates (the
[key](#c1-create-the-hub-once-admin) goes into `protops_aws.env`), and IMDSv2 on the API host. The API's other tuning knobs
(`PROTOPS_SKY_ANY_GPU`, `PROTOPS_SKY_CPUS`, `PROTOPS_SKY_MEMORY`, `PROTOPS_SKY_START_TIMEOUT`, `PROTOPS_SKY_USD_PER_HOUR`, `PROTOPS_SKY_SPOT`) have defaults and are not
exposed here yet.

**Set per run, not for the hub:** `protops run submit --gpu T4 --shards N`, `protops runner start --n-parallel K --spot
--max-lifetime 2h`. The hub's `max_nodes` and `max_lifetime` are the ceiling those flags cannot exceed.

**What changes the bill** (while the hub exists, even with no run): the API host (`api_instance_type`), the database
(`db_instance_class`, `db_storage_gb`, `db_backup_days`), the images (`ecr_keep_images`, how many models you push), and the fixed
public IP. Per run: the GPU VMs. The bucket and the state are cents. `monthly_budget_usd` only warns; `max_nodes` and
`max_lifetime` are the limits that act.

**A typical first apply, and one with everything spelled out:**

```bash
protops up --aws --region us-east-2                                                                  # all defaults
BUDGET_EMAIL=you@example.com API_DOMAIN=api.yourdomain.com protops up --aws --region us-east-2      # with an alarm and your own name
```

and in `infra/aws/terraform.tfvars` (only the lines you want to change):

```hcl
max_nodes             = 2        # at most 2 GPU VMs per start
max_lifetime          = "2h"     # a VM's runner stops after 2 hours
db_skip_final_snapshot = true    # destroy leaves no snapshot behind
```

---

## Connecting a terminal to an API: reference

Each setup above ends with one `protops login` (once per setup, not per terminal). It checks the API answers (and takes your key), then **remembers** it in
`~/.config/protops/env` (readable by you alone), so every new terminal is connected already:

```bash
# Examples for different logins
protops login --url http://localhost:8000                      # A. local: no key
protops login --url http://lab-1:8000                           # B. lab box: asks for the key your admin gave you (hidden)
protops login --from protops_aws.env                               # C. cloud: the file the hub's admin gave you
protops whoami                                                 # where am I connected, does it answer, does it run my code?
```

- **To switch setups, log in again.** The new login replaces the old one. `protops whoami` always says which API you are on, and `run submit`,
  `runner start` and `run cancel` print `-> <the API>` before they change anything.
- **The last login wins, in every terminal.** The `protops` command (the `bin/protops` of [section 0](#0-all-setups-the-tools-once)) always uses the API you logged in to last,
  even if a terminal still has an old `export PROTOPS_API_URL=…` or `PROTOPS_API_KEY` from `source protops_aws.env`: it ignores them.
  To use another hub in one terminal only, point it at that hub's own file: `PROTOPS_ENV_FILE=~/hub2.env protops login --url …` once, then
  `export PROTOPS_ENV_FILE=~/hub2.env` in that terminal. Scripts never read the login either.
- **Scripts that touch a hub name it: `--env FILE`.** `cloud/smoke.sh`, `cloud/restart_api.sh`, and `lab/smoke.sh` need `--env FILE` (no default): `protops_aws.env` for the cloud, or your login file `~/.config/protops/env` (it has
  the same `NAME=value` lines). The script clears any `PROTOPS_API_URL`, `PROTOPS_API_KEY`, `PROTOPS_REGISTRY` and `AWS_REGION` the terminal
  had, then uses only that file, so an old `export` or the hub you logged in to last can never redirect a script that rents machines.
- **See what is on the hub.** `protops models list` prints one line per model in the hub's registry (ECR, or the lab box's Docker: `mock-model`, the short name `--model` takes; `--local` lists the images built on this machine instead). The API's role needs `ecr:DescribeRepositories` (on `repository/*`, not only `protops*`) + `ecr:DescribeImages`: a hub built in older versions needs a `terraform apply` (re-run `protops up --aws`) for it;
  `protops models list --all` prints every tag. `protops images push` ends with `submit with: protops run submit --model <name> …`.
- **What the API runs.** `GET /api/v1/version` (behind the key) is what `whoami` reads: the API's commit and registry.
- **The key is a password.** Do not paste it into a shared channel; `protops login` asks for it (hidden) when the API wants one, so it never lands in your shell history or in `ps`. `--key` exists for scripts; the key comes only from `--key`, `--from FILE` or that prompt, never from a `PROTOPS_API_KEY` already in the terminal.

## Switching between A, B and C

Nothing is rewritten: the same CLI, the same commands. `protops login` to another API
and the same command goes there (in every terminal: the last login wins; for one terminal only, give it its own login file with `PROTOPS_ENV_FILE`, see [Connecting a terminal](#connecting-a-terminal-to-an-api-reference)); `protops whoami` says where you are; each API has its own DB and storage, so a run lives where it was submitted.
Which launcher an API uses (`PROTOPS_LAUNCHER=local|ssh`) is its own setting, not a flag you type.

---

## Appendix: shell idioms used on this page

You do not need to know shell to follow the guide, but the same few idioms come back in every part. Here they are once.

| You see | What it does | Why the guide uses it |
|---|---|---|
| `export NAME=value` | Sets an **environment variable** for this terminal *and* for every program started from it. Without `export` the value would stay private to the shell. | protops reads its settings from environment variables (`PROTOPS_API_URL`, `PROTOPS_API_KEY`, …) first, then from the file `protops login` wrote. |
| `NAME=value command` | Sets the variable **for that one command only**; the terminal is unchanged afterwards. | `RUNNER_GPUS=0,1 docker compose up -d api` changes the GPU list for that start, not for the rest of your session. |
| `$(command)` | **Command substitution**: runs `command` and pastes its output in place. | `scripts/up.sh` writes `PROTOPS_TOKEN_SECRET=$(openssl rand -hex 32)`, a freshly generated random secret, into `.env`. |
| `source file` (or `. file`) | Runs the lines of `file` **inside the current terminal**, so variables it sets stay with you. A plain `./file` would run in a child process and everything it set would be lost on exit. | Loading `protops_aws.env`. |
| `set -a` … `set +a` | `set -a` means "**a**utomatically `export` every variable that is set from now on"; `set +a` switches that off again (the `+` undoes the `-`). | `protops_aws.env` is a plain list of `NAME=value` lines with no `export`. `set -a; source protops_aws.env; set +a` loads the file **and** exports each line, so the `protops` CLI (a child process) can see them. |
| `chmod 600 file` | File permissions in octal: **6** = owner may read and write, **0** = group nobody, **0** = others nobody. | `.env` and `protops_aws.env` hold secrets; only your user may read them. |
| `a && b` | Run `b` only if `a` **succeeded** (exit code 0). | `docker compose up … && docker compose run … migrate`: no migration against an API that failed to start. |
| `a \| b` | The **pipe**: the output of `a` becomes the input of `b`. | `docker save … \| ssh … docker load` streams an image to another machine with no registry. |
| `\` at the end of a line | The command continues on the next line. | Long `protops run submit …` commands stay readable. |
| `# text` | Everything after `#` is a comment; the shell ignores it. | Notes on each line, safe to paste with the command. |
| `~` and `$HOME` | Your home directory (for example `/home/you`). | `~/.config/protops/env` (where `protops login` remembers the API), `~/.ssh`. |

And the programs the commands call, in the order they appear:

| Command | What it does here |
|---|---|
| `pyenv install -s 3.11.7` / `pyenv local 3.11.7` | Installs that Python (`-s` = skip if already installed) and pins it for this folder via a `.python-version` file. |
| `pipenv install --dev` | Creates the project's virtual environment and installs runtime **and** development dependencies from the `Pipfile`. `pipenv run …` runs a command inside it. |
| `openssl rand -hex 32` | 32 random bytes printed as 64 hex characters: a good secret. (`-hex 24` gives a shorter 48-character key.) |
| `stat -c %g /var/run/docker.sock` | Prints the numeric **group id** that owns the Docker socket, so the API container can be added to that group and talk to Docker. |
| `hostname` | This machine's name. |
| `docker compose up -d --build postgres api` | Starts those two services from `docker-compose.yml` in the background (`-d` = detached), rebuilding their image first (`--build`). |
| `docker compose run --rm migrate` | Runs the one-off `migrate` service once (`--rm` removes its container afterwards): creates or upgrades the DB schema. |
| `docker compose ps` / `logs` | Lists the services and their state / shows their output. |
| `curl -s URL` | Fetches a URL; `-s` (silent) hides the progress bar so only the answer prints. |
| `mkdir -p dir` | Creates the folder, with parents; no error if it already exists. |
| `ufw allow from 10.0.0.0/24 to any port 8000` | Firewall rule: accept connections to port 8000 **only** from that address range (`/24` = the first three numbers are fixed). |
| `ssh user@host` | Opens a shell on another machine (`user@host` = who on which machine). |
| `xdg-open URL` | Opens the URL in your default browser (Linux). On macOS use `open`. |
| `aws sts get-caller-identity` | Prints which AWS account and user your credentials belong to: the "am I spending in the right place?" check. |
| `terraform version` / `apply` / `destroy` | Terraform describes infrastructure as files; `apply` creates it, `destroy` deletes it (the scripts wrap both and ask first). |
