# Reference: scripts and the protops CLI

**[protops](../../README.md)** › **[Docs](../README.md)** › Scripts and the protops CLI

### Scripts

`scripts/` holds the one-command helpers: start the stack (`scripts/up.sh`), build a model (`scripts/build_model.sh`, also `protops build <model>`; `protops build runner` builds the protops image with this checkout's commit stamped in), create or restart the cloud hub
(`scripts/cloud/*.sh`; `protops up --aws` / `protops infra destroy aws` run `apply.sh` / `destroy.sh` with your arguments), and smoke-test a lab box. **[scripts/README.md](../../scripts/README.md)
says what each one does, what it costs and what it touches.** Scripts that act on a real hub take `--env FILE` and ignore your terminal's own settings.

### The `protops` CLI

`protops` talks to the API: it needs `PROTOPS_API_URL` (and `PROTOPS_API_KEY` when the API has a key), and nothing else,
in every setup. Locally, run it as `protops` ([setup section 0](../setup.md#0-all-setups-the-tools-once) puts it on your PATH); in the image, use
the `cli` role. Every command goes through the API: `run submit`, `run prep`, `sequences|structures import` included. Two things
are read on your own machine and sent to it: the input files you name, and (for `run prep --model` and `run submit --model-endpoint`)
the model's recipe, which needs Docker for an image and the container's address for an endpoint.

In the commands below `RUN-7` stands for the number your own run was given.

**Runs**

```bash
# queue a score run on the mock model (a short pause per item, so you can watch it)
protops run submit --model-endpoint http://localhost:8101 --task score \
        --sequences tests/fixtures/example.fasta --param delay_s=0.2
#   RUN-7  <uuid>
#   queued: 1 shard · gpu none (cpu)
#   start it:  protops runner start --run RUN-7
protops runner run --run RUN-7         # serve it here, in the foreground; exits when the run is done
# …or in the background, as a container:   protops runner start --run RUN-7 [--n-parallel 2]
# …or both steps at once:                   protops run submit … --start-runner [--n-parallel 2]
protops run wait RUN-7 --timeout 30m   # block until it ends; exit 1 unless it succeeded

protops run status RUN-7                # progress, gpu, each shard + who runs it (or how to resume it), eta, report link
protops run result RUN-7 --format csv   # fasta | csv | json; one row per (sequence, structure) pair
protops run logs RUN-7 [-f]           # the runner's + the model's own output, merged by time (--model / --runner)
protops run shell RUN-7 [--runner]    # a shell inside its model's (or runner's) container, found for you
# what is running now
protops run list --status running
protops run cancel RUN-7                # the orchestrator stops at its next poll
protops run reproduce RUN-7 [--rebuild]  # the same run again: same inputs and the recorded model image (see Reproduce a run)
```

`submit` only **queues** the run: `--gpu A10G` (or `A100:4`, `any`)
says what it needs (default: none = CPU), `--shards N` splits its input items into N
even ranges that can run in parallel (default 1), and `PROTOPS_USER` (default: your OS
user) is recorded as `submitted_by`. Nothing starts and nothing costs money until a
user starts a runner for it.

A container serves exactly one run (a second `POST /run` gets 409).
protops never stops a `--model-endpoint` container, because it didn't start
it, so recreate it before the next run:
`docker compose --profile models up -d --force-recreate mock-model`.

**Inputs: one value per flag**. Many items go in an
ids file, one `SEQ-n` / `STR-n` / uuid per line (`#` comments allowed):

| Flag | One item | Many items |
|---|---|---|
| `--sequences` | `SEQ-142` · uuid · `seq:MKTAYIAK` | `variants.fasta` · `ids.txt` · `RUN-7` (its outputs) |
| `--structures` | `STR-31` · uuid · `target.pdb` | `ids.txt` · `RUN-7` |

```bash
protops run submit --model-endpoint http://localhost:8101 --task score --sequences variants.fasta --structures STR-31  # N × 1
protops run submit --model-endpoint http://localhost:8101 --task score --sequences RUN-7                              # score a generate run's output
```

Files and `seq:` are imported into the catalog first; nothing is fetched from
the web.

**Bleaching**: every input is cleaned with the model's own recipe before it's sent,
when its shard starts (the model is pinned at submit, so every shard gets the same one). Inputs
the recipe can't clean are skipped, never sent half-cleaned; `run result` lists them.

```bash
# preview the model image's own bleaching recipe on a PDB file
protops run prep --model protops-model-esm-if:latest --structures tests/protops_prep/fixtures/mixed.pdb
#   -> what would be removed / skipped, nothing kept (the image's recipe, read without loading the model)
protops run prep --model-endpoint http://localhost:8101 --structures tests/protops_prep/fixtures/mixed.pdb
# run it, changing one setting of the model's own steps for this run only
protops run submit --model-endpoint http://localhost:8101 --task score --structures STR-31 \
        --prep drop_hetatm.keep=HEM            # change a setting of the model's own steps, for this run only
```

**Runners: what actually runs a run**. A runner serves one run: it
claims the run's shards, starts each model next to itself on the GPUs it leased (none
for a CPU run), writes the results and exits. Nothing runs, and nothing costs, until
one is started.

```bash
protops runner run --run RUN-7                       # be the runner yourself, in this terminal (no image needed)
protops runner start --run RUN-7 [--n-parallel 2]    # the API starts a runner container for that run (its launcher)
protops runner start --run RUN-9 --wait 30m           # the box's GPUs are busy (the error names who holds them): wait for one
protops runner start --run RUN-7 --spot --dry-run             # cloud: current spot $/h per zone + your spot quota, rents nothing
protops runner start --run RUN-7 --spot --spot-wait 12h       # cloud: start on spot when capacity exists; the API gives up after 12h
protops runner start --run RUN-8 --hold-on-failure 30m   # a failed shard keeps its model up 30 min: protops run shell RUN-8
protops run submit … --start-runner                  # submit + start a runner for it, in one go
docker compose --profile runner run --rm runner --run RUN-7   # a runner inside the local stack
protops runners list [--alive] [--run RUN-7]         # who runs what, where, on which GPU; dead / stopped ones too
protops runners stop RNR-5 [--now]                   # drain it (and its children); --now: hand its shards back
protops dashboard                                    # prints the web UI's address (with ?key= when PROTOPS_API_KEY is set): Workloads shows runners, hosts + GPUs, interrupted / waiting runs (live, 3 s)
protops seed                                         # the demo data (crambin, a generate run and a score run) into the local database; idempotent
BUDGET_EMAIL=you@example.com protops up --aws --region us-east-2   # create the cloud hub (≈ $45/month); `protops infra destroy aws --region us-east-2` removes it
PROTOPS_API_KEY=$(openssl rand -hex 24) docker compose up -d api   # the API and its page behind a key: open /?key=… once
scripts/lab/smoke.sh --env ~/.config/protops/env --ssh alice@lab-1 --gpu any      # on the REAL lab box: 8 items once, 2 at a time, never two models on one GPU
```

**A run on the lab box** (step-by-step setup for local and the lab box, with the hub's admin notes: [docs/setup.md](../setup.md#b-lab-box-setup)).
The API runs on a machine you own and starts the runners there; close the laptop and the run goes on. **GPUs are
optional**: a CPU-only box works, and a run without `--gpu` is a CPU run that needs no GPU and no NVIDIA toolkit (a
run that asks for a GPU the box doesn't have is refused, naming the difference). Once, on the lab box: Docker (+ the
NVIDIA container toolkit, only for GPU runs), and the compose stack with a `.env` holding the API key and the token
secret. Your laptop needs only the API's address and key: no DB, no storage mount, nothing else.

```bash
# on the lab box, once (the full .env: docs/setup.md B.1)
printf 'PROTOPS_API_KEY=%s\nPROTOPS_TOKEN_SECRET=%s\nDOCKER_GID=%s\nRUNNER_GPUS=0,1\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 32)" "$(stat -c %g /var/run/docker.sock)" > .env
# start Postgres and the API, then create the database tables
docker compose up -d --build postgres api && docker compose run --rm --build migrate
# from the laptop: ship the images, then run
protops login --url http://lab-1:8000
protops images push runner --to ssh:alice@lab-1          # or, with a registry: export PROTOPS_REGISTRY=ghcr.io/you
protops images push mock-model --to ssh:alice@lab-1      #   then: protops images push runner / mock-model (pinned by digest)
protops runner start --run RUN-8 --n-parallel 2         # the box's API starts it, with the box's Docker
```

**Import into the catalog**

```bash
protops sequences import NP_000508.gp      # FASTA or GenBank, format from the suffix -> SEQ-n  142 aa  Homo sapiens
protops structures import 4HHB.pdb         # -> STR-n, every chain listed
```

**Models**

```bash
protops models list                    # one line per model, with the short name --model takes (--all: every tag)
protops models inspect mock-model                          # a short name or a full image (models list --all); run it, print /metadata + check its bleaching recipe
```

**Reports and logs.** Every run writes a self-refreshing HTML report (`run
status` prints its location) and one full log in protops-storage at
`runs/RUN-<n>/log.txt` (`RUN.log_uri`, linked from the report), for
succeeded, cancelled and failed runs. The runner's own output (claims, why it
stopped) is in your terminal, or `docker logs` of its container. There's no MLflow in this
project, so no `mlflow ui` to start.

```bash
protops run logs RUN-7 --model                                 # a model's stdout/stderr (tracebacks!), kept after its container is gone
cat ./data/storage/runs/RUN-7/log.txt                          # the run log (local storage), named by the run's handle
```

