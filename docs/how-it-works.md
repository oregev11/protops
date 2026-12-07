# How it works

**[protops](../README.md)** › **[Docs](README.md)** › How it works

What protops believes, the loop it's built around, and the parts that make it run.

### The core idea: sequence → DB → model (score or generate) → DB

Researchers bring reference sequences and structures into protops' own **catalog** (a SQL database for sequences, file
storage for structures and other artifacts). protops then offers two kinds of run:

1. **A generative run** uses a model to produce new sequences and/or structures, and, depending on the model, scores
   for what it generated.
2. **A score run** rates existing sequences and/or structures for viability: yours, or the ones a generative run made.

The products of one run can be the input of the next: generate, score what came out, generate again from the best.
Today you chain the runs yourself, one `protops` command each ([Tutorial 4](tutorials.md#tutorial-4-your-own-protein-from-genbank--pdb-to-scored-designs) does
exactly this). A future version will let you describe a modular pipeline so that the chaining happens automatically.
Every result lands back in the catalog, linked to the run that made it, so the next round starts from what the last
one found.

```mermaid
flowchart LR
    %% INPUT
    Researcher["Researcher"]

    %% DATA
    subgraph Catalog["Catalog"]
        DB[("protops-db<br/>sequences · structures · runs · scores")]
        Storage[("protops-storage<br/>structure files · reports · logs")]
    end

    %% APPLICATION
    subgraph Pipeline["Generate → Score"]
        Generate["Generate run"]
        Score["Score run"]
    end

    %% FLOW
    Researcher -->|import UniProt / PDB / files| DB
    DB --> Generate --> Score
    Generate -->|new candidates| DB
    Score -->|scores| DB
    Generate --> Storage

    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px

    class Researcher client
    class Generate,Score app
    class DB,Storage data
```

### The protops commandments

1. **Every result is traceable.** Every generated sequence, structure and score
   links to the run that produced it, and every derived sequence links to its
   parent. Nothing is an anonymous file.
2. **Every run is reproducible.** A model ships as its own versioned Docker image
   with weights baked in, and the run records which model, version, parameters
   and inputs it used. Re-running means pulling the same image, not guessing
   what was installed.
3. **One place of record.** Sequences, structures, runs and scores live in one
   Postgres DB (`protops-db`). Files (structures, reports, logs) live in
   `protops-storage`; the DB only holds their URI.
4. **A new model is a plug-in, not a code change.** Every model speaks the same
   4-endpoint HTTP contract (`/health`, `/metadata`, `/run`, `/results`). Adding
   one means writing a small adapter and a Dockerfile; nothing else in the
   pipeline changes.
5. **Nothing is lost mid-run.** Results are written as they arrive, page by page.
   A crashed or cancelled run keeps everything it already produced.
6. **Config decides where it runs, never code.** All settings come from env vars.
   The DB, storage, compute and the run itself can each be local, remote or
   cloud independently, without a rebuild.
7. **One image, many roles.** The whole app is one Docker image that runs as
   `serve`, `migrate`, `seed`, `cli` or `runner`.
8. **People see readable ids.** `SEQ-142`, `STR-31`, `RUN-7` everywhere: the CLI,
   the UI, the DB (`hid` column) and storage file names. The uuid stays
   underneath as the primary key.
9. **Simple over clever.** Every swappable piece (storage target, model adapter,
   import/export format, task, bleaching step) is one small interface picked by
   name or config, not a plugin system.
10. **Every model gets inputs it can take, and you can see how.** Each model
    declares a bleaching recipe (drop waters and ligands, keep protein chains,
    reject letters it can't read…); protops cleans every input with it before the
    model sees it and records the recipe on the run. No residue is changed
    silently.

### How containers are used

protops runs **two kinds of containers**, and Docker is how it keeps a run reproducible and a model swappable.

- **The runner image, `protops`.** The application itself, one image with many roles (`serve`, `migrate`, `runner`, …).
  A *runner* is this image started for one run.
- **A model image, `protops-model-<name>`.** One per model, with the model's code and weights inside. The runner starts
  one next to itself for each shard of work (a sibling container, through the machine's Docker socket) and talks to it
  over HTTP. The model never sees the database or the storage.

```mermaid
flowchart LR
    %% INPUT
    User["You<br/>protops CLI"]

    %% APPLICATION
    API["protops API<br/>(the only client of the DB and storage)"]

    subgraph GPU["Any machine with Docker (laptop, lab box, rented VM)"]
        Runner["runner container<br/>image: protops"]
        Model["model container<br/>image: protops-model-name"]
    end

    %% FLOW
    User --> API
    Runner -->|"claims shards, sends results"| API
    Runner -->|"/health /metadata /run /results"| Model

    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    class User client
    class API,Runner,Model app
```

**How a model is integrated.** Every model speaks the same four-endpoint HTTP contract. Each model is one folder,
`models/<name>/`, with three files: `adapter.py` (translates between the model's own library and the contract),
`main.py` (serves it with the shared harness) and a `Dockerfile` (bakes the weights in). Nothing else in protops changes
when you add one. You do not have to write the folder by hand: the `/create-model-wrapper` skill in Claude Code takes a
Hugging Face id, a git repository or a Docker image and writes the adapter, the Dockerfile and its tests, then builds
and smoke-tests the image ([details](development.md#model-images-models)). `scripts/new_model.py` writes just the starting scaffold.

**How the code version of each run is managed.** Docker tags such as `latest` move, so protops never trusts one.
The runner image is built from a git commit, and that commit is baked into the image and recorded on every run it submits
(`runs.git_sha`). The commit recorded on a run is the one of the checkout the CLI submitted from (the CLI sends it); an older CLI sends none, and the API then records its own (`PROTOPS_GIT_SHA`, or `unknown` when its image has no commit). When an image is pushed to a registry it is tagged with the 12-character commit, and the push refuses a
checkout with uncommitted changes, so a tag always names code anyone can check out. A model is pinned by its **digest**
(`@sha256:…`, an address that can never mean different code) when the run starts, and the run records it (`runs.model_image`).
`--model mock-model` means "the newest push": `images push` moves `:latest` for model images.
Re-running means pulling the same image, not guessing what was installed.

**How containers are shipped.** The image is built once, then each machine gets it in the way its setup allows:

| Setup | The runner image reaches the machine by | A model image reaches it by |
|---|---|---|
| **Local** | it is already on your disk (`docker compose build`) | `protops build <name>`, already on your disk |
| **Lab box** | `protops images push runner --to ssh:you@box` (streamed over ssh), or a registry | the same command with the model's name |
| **Cloud** | `scripts/cloud/apply.sh` or `restart_api.sh` pushes it to your registry (ECR); the rented VM logs in and pulls it | `protops images push <name>` to ECR; the VM's runner pulls it by digest |

The full story, with the Dockerfile step by step and what to do when the code changes, is in
[Docker images: versioning and shipping](development.md#docker-images-versioning-and-shipping).

### Mode of action: local, lab box, cloud

protops runs in one of three setups. They share the same code and the same image; they differ only in
**which machine the API runs on** (the API is the only thing that holds the access to the DB and the storage, and it starts the
runners) and where the models run. You always drive it from the same place: the `protops` command in your
terminal, which needs only `PROTOPS_API_URL` (and `PROTOPS_API_KEY`). A runner on a GPU machine holds a short-lived
token for its run and nothing else: no DB password, no storage path.

> [!NOTE]
> **The API is the center of protops.** In all three setups it is the one service that
> (1) **you talk to**: the `protops` CLI only ever calls the API;
> (2) **The API talks to the storage and the DB**, wherever they are (a folder, a lab disk, S3, RDS): at run time nothing else touches them;
> (3) **The API starts the runners**: it launches them and hands each one its run token.
>
> Setups differ in where the API lives and which launcher it uses, never in this role.


```mermaid
flowchart LR
    %% INPUT
    You["you: protops CLI<br/>PROTOPS_API_URL"]

    %% LOCAL
    subgraph Local["Local: everything on your machine"]
        LAPI["API (container)"]
        LRun["runner + models<br/>(docker)"]
        LData[("DB + storage")]
    end

    %% LAB BOX (ss)
    subgraph Lab["Lab box: another computer via SSH"]
        BAPI["API (Container)"]
        BRun["runner + models (GPUs)<br/>(docker)"]
        BData[("DB + storage")]
    end

    %% CLOUD
    subgraph Cloud["Cloud: everything rented"]
        CAPI["API"]
        CRun["runner + models<br/>(skypilot VMs)"]
        CData[("RDS + S3")]
    end

    %% FLOW
    You --> LAPI
    You -. "HTTP + key" .-> BAPI
    You -. "HTTP + key" .-> CAPI
    LAPI --> LData
    BAPI --> BData
    CAPI --> CData
    LAPI -- "starts" --> LRun
    BAPI -- "starts" --> BRun
    CAPI -- "rents" --> CRun
    LRun -- "token" --> LAPI
    BRun -- "token" --> BAPI
    CRun -- "token" --> CAPI

    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    class You client
    class LAPI,BAPI,CAPI,LRun,BRun,CRun app
    class LData,BData,CData data
```

| | **Local** | **Lab box** | **Cloud** |
|---|---|---|---|
| How it works | Everything is on your machine: the API (with the DB and the files) and the runner it starts. Closing the lid stops the run. | A lab server with GPUs runs the API, the DB, the storage and the models. You submit and start the run from your terminal over HTTP; the box keeps working if you close the laptop. | Everything is rented in the cloud: a managed DB, an S3 bucket and a GPU machine started for each run (and gone after it). The always-on part (API host, DB) costs about $30/month; the GPU VMs only while a run is going. |
| CLI points at | `PROTOPS_API_URL=http://localhost:8000` | `PROTOPS_API_URL=http://lab-1:8000` + `PROTOPS_API_KEY` | the cloud API's URL + key |
| The API starts runners with | `PROTOPS_LAUNCHER=local` (its Docker) | `local` on the box (or `ssh` to a box it does not run on) | `skypilot` |
| Setup guide | [setup.md, part A](setup.md#a-local-setup) | [setup.md, part B](setup.md#b-lab-box-setup) | [setup.md, part C](setup.md#c-cloud-setup-aws) |

#### Switching between modes

Nothing is rewritten when you move between local, lab box and cloud: the same CLI, the same commands. **Switching is pointing the CLI at another
API**, and the API you point at decides everything else.

```
 protops login --url http://localhost:8000          ──►  Local      (this machine's API)
 protops login --url http://lab-1:8000              ──►  Lab box    (the box's API)
 protops login --from protops_aws.env               ──►  Cloud      (the hub's API)
        │
        └─ the last login wins, in every terminal.  protops whoami says which API you are on.
```

- **The last login wins.** `protops` talks to the API you logged in to last, in every terminal, even if a terminal still exports an old
  `PROTOPS_API_URL`. To use another API in one terminal only, give it its own login file: `export PROTOPS_ENV_FILE=~/hub2.env`
  (then `protops login` there writes that file).
- **Each API has its own database and storage.** A run, a sequence or a structure lives where it was submitted or imported; switching
  does not move it. Submit again on the other API.
- **Each setup needs its images in its own place:** built on your machine (local), shipped over ssh (`protops images push … --to ssh:you@box`),
  or pushed to your registry (`protops images push …`, cloud). The model name you type, `--model mock-model`, stays the same.
- **Who starts the runners is the API's setting,** not a flag you type: `PROTOPS_LAUNCHER=local` on your laptop and on a box, `skypilot` in the cloud.
- **Scripts do not follow your login.** The scripts that touch a hub (`scripts/cloud/smoke.sh`, `restart_api.sh`, …) take `--env FILE`, so
  a script never acts on the hub you happened to log in to last ([setup.md](setup.md#connecting-a-terminal-to-an-api-reference)).

The step-by-step version is in [setup.md, "Switching between A, B and C"](setup.md#switching-between-a-b-and-c).

#### The two credentials: the API key and the run token

Every setup uses the same two credentials. Knowing which one lives where is most of what "setup" means.

| | **API key** (you) | **Run token** (a runner machine) |
|---|---|---|
| Looks like | a long random string you choose (`openssl rand -hex 24`) | `prt1.<payload>.<signature>` |
| Set as | `PROTOPS_API_KEY` in **your terminal** (and on the API, which checks it) | `PROTOPS_API_TOKEN` on **the runner**, set by the launcher: you never type it |
| Who it is for | people: the CLI, the web UI (`?key=` once, then a cookie) | one runner, for **one run** |
| What it opens | everything: submit, start, results, catalog, SQL console, and making run tokens | only that run's runner and storage routes. It cannot read the catalog, touch another run or mint another token (HTTP 403) |
| Made by | you, once, on the API machine | the API, each time a runner is started (`POST /api/v1/runs/{run}/runner-token`), signed with `PROTOPS_TOKEN_SECRET` |
| Lifetime | until you rotate it (`PROTOPS_API_KEY_PREVIOUS` keeps the old one working meanwhile) | 72 h (`PROTOPS_RUN_TOKEN_TTL_S`); the API hands a runner a fresh one in a heartbeat reply once less than half is left, so a long run never outlives it |
| If it is missing | **local-only:** no key, no check (only loopback). Otherwise 401, or `serve` refuses to start with `PROTOPS_EXPOSED=1` | no `PROTOPS_TOKEN_SECRET` on the API: it cannot make tokens (`runner start` fails with 503) and every runner route answers 401 |

A run token is **stateless**: the API checks the signature, so there is no token table. A leaked one is useful only for
its own run until it expires, and rotating `PROTOPS_TOKEN_SECRET` (the old one stays valid via
`PROTOPS_TOKEN_SECRET_PREVIOUS`) ends all of them. A runner machine never holds the API key, a DB password or a
storage path. Details: [`src/protops_service/tokens.py`](../src/protops_service/tokens.py).

```mermaid
sequenceDiagram
    autonumber
    participant Ad as Admin (you, once)
    participant U as You (protops CLI)
    participant A as API (the only token issuer)
    participant L as Launcher (local · ssh · skypilot)
    participant R as Runner (the GPU machine)

    rect rgba(100,116,139,0.15)
    Note over Ad,A: SETUP, once: who creates the two secrets
    Ad->>A: API key: the admin chooses it (cloud: Terraform)
    Ad->>A: token secret: stays on the API
    end

    rect rgba(99,102,241,0.14)
    Note over U,A: API KEY: for PEOPLE · created by the admin · held by you
    U->>A: runner start --run RUN-7 · sends the API key
    A->>A: checks the key, then MINTS a run token for RUN-7 (signed with the token secret)
    end

    rect rgba(16,185,129,0.14)
    Note over A,R: RUN TOKEN: for MACHINES · created ONLY by the API · valid for RUN-7 only
    A->>L: start a runner with API URL + the run token
    L->>R: hands over the run token (env · ssh stdin · SkyPilot secrets)
    R->>A: claim a shard, heartbeat, post results · sends the run token
    A-->>R: heartbeat reply: a NEW run token (made by the API) when under half of 72 h is left
    end

    rect rgba(239,68,68,0.12)
    Note over R,A: what a run token can NOT do
    R-xA: mint a token, read the catalog, touch another run → 403
    end
    Note over L,R: the runner never holds the API key, a DB password or a storage path
```

**Read it by colour:** grey = the two secrets are created once on the API machine; indigo = the **API key**, which
people send; green = the **run token**, which only the API creates and which machines send; red = what a run token is
refused. `PROTOPS_TOKEN_SECRET` never leaves the API.

#### Local: everything runs on your machine; what you set up, and the tokens

> [!NOTE]
> **Local means local: every part runs on this one machine.** The CLI, the API, Postgres, the storage folder, the
> runner and the model containers are all here. No server, no cloud account, no network between machines, no API key.
> The run token is made and used inside this machine, and never leaves it.

```
 YOUR MACHINE (laptop / workstation): nothing outside it
 ┌────────────────────────────────────────────────────────────────────────────┐
 │  protops CLI ──http://localhost:8000──► API ──► Postgres + ./data/storage  │
 │                                          │ starts (Docker socket)          │
 │                                          ▼                                 │
 │                runner container ──► model container                        │
 │                (holds the run token)  (GPU only if you have one)           │
 └────────────────────────────────────────────────────────────────────────────┘
```

**Setup (once; [setup.md, part A](setup.md#a-local-setup)).** Docker Compose starts Postgres and the API on
your machine (so the DB and the files stay here too). The API needs one secret to make run tokens and two facts about the
machine so it can start runners as sibling containers; `scripts/up.sh` writes them to `.env` **once** (it never overwrites one you have):

```bash
scripts/up.sh                                          # .env once, builds, starts Postgres + the API, creates the tables
protops login --url http://localhost:8000              # once: remembered for every new terminal (protops whoami checks it)
```

- **No API key.** The API is reachable only from this machine, so `PROTOPS_API_KEY` is unset and nothing is checked.
- **The token's path.** `protops runner start --run RUN-7` asks the API (a plain call, no key) to start a runner. The API mints a token for RUN-7, and its **local launcher** starts the runner as a sibling container through the host's Docker socket, with `PROTOPS_API_URL` (a `localhost` URL is rewritten to the host's address so the container can reach it) and `PROTOPS_API_TOKEN` in the container's environment. The runner starts the model as another container on the same machine.
- **Close the lid and the run stops**: because everything, including the runner, is on your machine, nothing keeps working without it. Resuming is an explicit `runner start`. (To keep a run going with the lid closed, use a lab box or the cloud.)
- Running a runner by hand (debugging): `export PROTOPS_API_TOKEN=$(protops run token RUN-7)`.

#### Lab box: what you set up, and the tokens

**Setup (once, by whoever runs the box; each user then does one export; [setup.md, part B](setup.md#b-lab-box-setup)).**
The *API, the DB and the storage* live on the box, so the box's `.env` is where the two secrets are made:

```bash
# on the box (clone the repo, then):
cat > .env <<ENV
PROTOPS_API_KEY=$(openssl rand -hex 24)             # the key your users put in their terminals
PROTOPS_TOKEN_SECRET=$(openssl rand -hex 32)        # signs the run tokens
DOCKER_GID=$(stat -c %g /var/run/docker.sock)
RUNNER_GPUS=0,1                                     # the box's GPUs (none: a CPU-only box)
PROTOPS_RUNNER_API_URL=http://host.docker.internal:8000   # how a runner container reaches the API on this box
ENV
# start Postgres and the API, then create the database tables
docker compose up -d --build postgres api && docker compose run --rm --build migrate
# on each laptop:
protops login --url http://lab-1:8000   # the box's address; asks for the key from its .env (hidden)
```

- **Two different secrets, two different jobs.** `PROTOPS_API_KEY` is what **people** show the API; it is shared by everyone you give it to (trust-based in v1) and is root-equivalent on the box, because the API holds the Docker socket. `PROTOPS_TOKEN_SECRET` never leaves the box: it only signs run tokens.
- **The token's path.** Your laptop sends `runner start` with the key. The API checks it, mints a token for that run, and starts the runner on the box with the same **local launcher** as in setup ①. A box the API does *not* run on is reached by the **ssh launcher**, which sends the token to the remote container over ssh's **stdin**, so it never appears in a command line or process list.
- **What a laptop and a runner hold.** A laptop: the API address and the key. A runner: the address and one run token. Only the API holds the DB password and the storage path, so there is no database port to open and nothing to mount; open **:8000 only** to the lab network (add TLS if the network is not yours).
- **Close the laptop and the run goes on**: the runner is on the box. `PROTOPS_EXPOSED=1` makes `serve` refuse to start without a key, a guard against exposing the box by accident.

#### Who holds what, in the three setups

| | **Local** | **Lab box** | **Cloud** |
|---|---|---|---|
| Your terminal | `PROTOPS_API_URL` | `PROTOPS_API_URL` + `PROTOPS_API_KEY` | `PROTOPS_API_URL` + `PROTOPS_API_KEY` (from `protops_aws.env`) |
| The API machine | `PROTOPS_TOKEN_SECRET`; DB + files | `PROTOPS_API_KEY`, `PROTOPS_TOKEN_SECRET`; DB + files | the same two, read from SSM Parameter Store; RDS + S3 |
| The runner machine | a run token | a run token | a run token |
| How the token gets there | container environment (local launcher) | container environment, or ssh stdin (ssh launcher) | SkyPilot `secrets` (hidden in its logs and dashboards) |
| Runner reaches the API at | `http://host.docker.internal:8000` (the host, from inside the container) | the same, set as `PROTOPS_RUNNER_API_URL` in the box's `.env` | `https://<api_domain>` through Caddy (`PROTOPS_RUNNER_API_URL`, set by Terraform) |

#### Cloud: what you set up, and the tokens

**Setup (once, by an admin with an AWS account; [setup.md, part C](setup.md#c-cloud-setup-aws)).** Terraform creates the
API host, the DB, the bucket and the secrets: Terraform generates the API key and the token secret itself (`random_password`) and stores them
in SSM Parameter Store, from where the API host reads them at boot. The admin never types either. Users get `PROTOPS_API_URL`
and the key from `scripts/cloud/env.sh` (the file `protops_aws.env`). The token path is the same as in the lab box; the only
difference is that rented VMs have changing addresses, so the API's HTTPS (443) is open to the internet and the run token
is what authenticates them. Details of the AWS side: [AWS architecture](deep-dives/aws-hub.md#aws-architecture-the-cloud-hub-in-detail).

Cloud in four one-liners (run once on AWS with the mock model on one T4; spot VMs, several VMs and real models are not verified yet; costs and prerequisites in [setup.md, part C](setup.md#c-cloud-setup-aws)):

```bash
BUDGET_EMAIL=you@example.com protops up --aws --region us-east-2   # create the hub; API_DOMAIN=api.you.org in front for your own name, else <ip>.sslip.io (≈ $30/month while it exists)
protops login --from protops_aws.env                                                           # point the CLI at it
scripts/cloud/smoke.sh aws --env protops_aws.env                                                                 # a tiny spot run (cents)
protops infra destroy aws --region us-east-2                                                               # remove everything
```

**Where the API fits.** The protops API (`serve` role, port 8000) is the front door for everything: the CLI's
`submit`, `status`, `result`, `logs`, `cancel`, `runner start`; the runners' claims, heartbeats and result pages;
the browser's catalog, table browser and SQL console. It is the only component with the DB and storage credentials.
The consequence: **the API must be up while a run is going**. A restart is fine (runners retry, and recent
heartbeats get a grace window); a long outage lets runners look dead and their shards get taken over.

**These are defaults, not walls.** Which machine a request goes to is decided only by `PROTOPS_API_URL` in your
terminal; which DB, which storage and which launcher an API uses are *its* env vars (`DATABASE_URL`, `STORAGE_*`,
`PROTOPS_LAUNCHER`). Change the URL and the same command goes elsewhere:

```bash
protops login --url http://localhost:8000     # local
protops login --url http://lab-1:8000          # the lab box (asks for its key)
protops runner start --run RUN-7                  # the API starts the runner, wherever it runs
```

### Security: what protects what, and the caveats

protops v1 is built for **a small group that trusts each other**, such as one lab. Three things protect it: *who may call
the API*, *what a machine that runs a model can do*, and *what the infrastructure exposes*. The design is the
same in the three setups; what differs is how much the network does for you.

| | **Local** | **Lab box** | **Cloud** |
|---|---|---|---|
| Who may call the API | anyone who can reach port 8000 on your laptop; no key by default | one shared key, `PROTOPS_API_KEY`; with `PROTOPS_EXPOSED=1` the API refuses to start without one | the same key, over HTTPS (Caddy gets a Let's Encrypt certificate) |
| Traffic | stays on your machine | plain HTTP on your network | encrypted (HTTPS) |
| Database | Postgres in `docker compose` (user `postgres`, password `postgres`) | the same, on the box | RDS in a private network: only the API host reaches it (plus your admin IP if you allow one), TLS required, encrypted at rest |
| Files | `./data/storage` on disk | on the box | an S3 bucket: private, TLS only, encrypted |
| What a runner can reach | the API, with a run token | the same | the same, from a rented VM whose IAM role can **only pull images** |

**The same in all three setups**
- **The API is the only client of the database and the storage.** No runner, no GPU machine and no laptop holds
  `DATABASE_URL` or storage credentials. A runner writes its files through the API.
- **A runner holds a run token and no database or storage credentials.** The token is signed by the API
  (`PROTOPS_TOKEN_SECRET`), names one run, expires, and is refused on every user route, so a stolen one cannot touch
  another run or the catalog. It is never put in a command line. On a cloud VM the runner also has a login that can only
  *pull* images from your registry, and, like every runner, the Docker socket (caveat 4).
- **The SQL console is read-only.** It logs in as a separate `protops_console` role that can only `SELECT`.
- **Costs have guards.** The API caps the number of rented VMs, the monthly budget and how long a VM may live
  (`PROTOPS_MAX_NODES`, `PROTOPS_MONTHLY_BUDGET_USD`, `PROTOPS_MAX_LIFETIME`). If you set `BUDGET_EMAIL` when you create the
  hub, AWS also emails you at 80% of the monthly budget.

**Caveats, so none of them is a surprise**
1. **Local ports are open to your network.** `docker compose` publishes the API on port 8000 and Postgres on 5544 on
   all interfaces, with the default passwords. On a network you do not trust, bind them to localhost
   (`127.0.0.1:8000:8000` in `docker-compose.yml`) or use a firewall.
2. **One shared key, no users.** Everyone with the key can see, run and cancel everyone's work; `--user` is only a label.
   Rotate with `PROTOPS_API_KEY_PREVIOUS`. Per-user permissions are not in v1.
3. **A lab box speaks plain HTTP.** The key crosses your network unencrypted. Fine on a trusted LAN; otherwise put TLS in
   front of it or use an ssh tunnel.
4. **The runner mounts the Docker socket.** That is how it starts model containers next to itself, and it is
   **equivalent to root on that machine**. Run protops only where that is acceptable.
5. **A model image is code you run.** Bleaching cleans a model's *inputs*; it is not a sandbox. Use images you built or
   trust, and pin them by digest.
6. **Cloud: port 22 of the VM group is open to the internet** (`vm_ssh_cidrs`, default `0.0.0.0/0`). SkyPilot reaches its VMs
   by public address from a controller whose address changes, so only a range can name it. VMs accept only SkyPilot's
   generated key. Narrow it, or move to private addresses and a NAT gateway (about $32/month), if that is not acceptable.
7. **Cloud: protect the admin's files.** `protops_aws.env` holds the API key and Terraform's state holds the database password:
   neither goes in git, and the state bucket stays private. Use a dedicated IAM user for the admin rather than the account
   root, and never share the AWS credentials, only the URL and the key.
8. **Cloud: a leaked `PROTOPS_API_KEY` is the main risk.** The API host has no ssh (SSM only), so there is no host key to
   lose, but anyone with the API key can start GPU VMs up to the guards above. Rotate it if it leaks.

### The building blocks

| Part | What it does |
|---|---|
| `protops-db` | Postgres + SQLAlchemy models and Alembic migrations. The schema of record ([DB tables](db-tables.md#db-tables)). |
| `protops-storage` | `put` / `get` / `delete` / `url_for` for files; a local path or AWS S3, picked by config. |
| `protops-core` | Plain in-memory `SequenceRecord` / `SequenceBatch`, shared by everything, including model images. |
| `protops-catalog` | Web UI + HTTP API: browse, import/export (UniProt, PDB, FASTA, GenBank, CSV), read-only SQL console. |
| `protops-cli` | The `protops` command: `up`, `build`, `down` (advice only), `login`, `whoami`, `dashboard --open`, `run submit/status/result/list/cancel`, `models list/inspect`, `sequences`/`structures import`. |
| `protops-job-maker` | Turns a submit into a queued `RUN` row with its shards; `start_job` starts one shard's model. |
| `protops-runner` | The **runner** (`protops runner run --run RUN-n`): serves one run, claims its shards, leases GPUs, runs `--n-parallel` child runners, survives takeover. Calls the orchestrator for each shard. |
| `protops-orchestrator` | The per-shard loop a runner runs: polls results, writes rows and files, tracks progress, handles cancel and crashes. Never imports the runner. |
| `protops-launchers` | Puts a runner for a run on a machine: `local` (`docker run`) today; `ssh` and `skypilot` later. The only part that differs between laptop, lab box and cloud. |
| `protops-compute` | Where model containers run. Today: an already-running container (`--model-endpoint`); planned: on-demand cloud GPUs. |
| `protops-model-harness` | The shared 4-endpoint server inside every model image; each model only adds an adapter (`models/`) with one method per task it supports (one model can do several tasks). |
| `protops-prep` | Bleaching: small named cleaning steps for structures and sequences; each model's recipe runs on every input before it's sent. |

Built today: everything above, with the mock model and ESM-IF on CPU. Not yet:
ESM2, on-demand GPU provisioning, run resume and cloud deployment (see
[Project status](../README.md#project-status)).

### Data model

```mermaid
erDiagram
    STRUCTURE }o--o| SEQUENCE : "structure of (optional: an imported structure has none)"
    RUN ||--o{ SEQUENCE : "generated"
    RUN ||--o{ STRUCTURE : "generated"
    RUN ||--o{ SCORE : "produced"
    SCORE }o--o| SEQUENCE : "scores"
    SCORE }o--o| STRUCTURE : "scored against"
    RUN ||--o{ RUN_INPUT : "inputs (IPT-n)"
    RUN_INPUT ||--|{ RUN_INPUT_PART : "was given (SEQ / STR)"
    SEQUENCE }o--o| RUN_INPUT : "made from"
    STRUCTURE }o--o| RUN_INPUT : "made from"
    SCORE }o--o| RUN_INPUT : "made from"
    RUN ||--|{ RUN_SHARD : "split into (SHD-n)"
    RUN ||--o{ RUNNER : "served by"
    RUNNER ||--o{ RUNNER : "parent of (--n-parallel)"
    RUNNER ||--o{ RUN_SHARD : "claims"
    COMPUTE_HOST ||--o{ RUNNER : "runs"
    COMPUTE_HOST ||--o{ COMPUTE_LEASE : "lends a GPU"
    RUNNER ||--o{ COMPUTE_LEASE : "holds"
```

A run's inputs are its **input items**, one `run_inputs` row each with a readable
id (`IPT-7`). What an item was given (a sequence, a backbone, or both) is its
`run_input_parts`. Every output points at the item it came out of
(`input_item_id`, shown as `input_item_hid`), so "what made this design" is
one hop, and that's also how a score knows its structure. Every column: [DB tables](db-tables.md#db-tables); the
field-level design: the docstrings of [`protops_db.models`](../src/protops_db/models.py).

Where runs execute: a run records its GPU and is split into
`n_shards` **shards** at submit. **A runner serves one run**: on a **compute
host** it leases the GPUs the run needs (none for a CPU run) and claims the run's
next free shard; with `--n-parallel K` a parent runner spawns K child runners. The
run's status and counts are the roll-up of its shards.

---

