<div align="center">

<p align="center"><img src="LOGO.png" alt="PROTops logo" width="300"></p>

# protops

**An open-source, self-hostable MLOps framework for agentic and human protein design.**

[![release](https://img.shields.io/github/v/release/oregev11/protops?label=release)](https://github.com/oregev11/protops/releases)
[![licence: MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)
![Python 3.11](https://img.shields.io/badge/python-3.11-3776ab?logo=python&logoColor=white)
![Docker](https://img.shields.io/badge/docker-ready-2496ed?logo=docker&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/postgresql-16-4169e1?logo=postgresql&logoColor=white)
![Self-hosted](https://img.shields.io/badge/self--hosted-laptop%20·%20lab%20box%20·%20AWS-64748b)

[Quickstart](#quickstart) · [Common workflows](#common-workflows) · [Choose your setup](docs/choose-your-setup.md) · [Tutorials](docs/tutorials.md) · [How it works](docs/how-it-works.md) · [Docs](docs/README.md)

</div>

---

Protops is a CLI-first framework for protein design, driven by you or by an LLM agent.
It is for **protein-design researchers and small labs** who run several models (folding, scoring, sequence and backbone design) and need
every run recorded, comparable and repeatable, without building that plumbing themselves; and for people building **agents** that drive such work.
It keeps a catalog of your protein sequences and structures and runs models on them, so you can:
- **Store** sequences, structures, runs data and metadata.
- **Score** designs: log-likelihood, pLDDT, RMSD, or any other number a model returns
- **Generate** new sequences
- **Generate** new structures
- Collect any other model output

The run configuration and results are saved in the protops catalog: SQL for sequences and metadata, storage/bucket for structures and artifacts.

**Any protein design model** can be plugged in through one small adapter, and the same setup runs on a laptop, on a shared GPU server, or on rented cloud GPUs.

Whether you run the models yourself or through an LLM agent, every configuration, input and output is logged and documented, and any run can be reproduced.
How it fits together: [`docs/how-it-works.md`](docs/how-it-works.md).

![Architecture: dashboard, researcher or AI agent via CLI, the protops API container, the catalog (Postgres + storage) and the CPU/GPU instance that runs the model](docs/architecture.png)

## What's included

**Wrapped models** (each is a folder under [`models/`](models/) with its adapter, Dockerfile, README and tests; the images are built on your machine, never shipped with weights, and some carry restrictive licences: [model licences](docs/model-licences.md)):

| Model | What it does | Worked example |
|---|---|---|
| `mock_model` | no ML: proves the pipeline end to end, the model of the quickstart below | [quickstart](#quickstart) |
| `esm2` | scores sequences (ESM-2 650M) | [PETase study](research/petase/README.md) · [ESM-2 vs measured ΔΔG](research/esm2_ddg/README.md) |
| `esm_if` | inverse folding: designs sequences for a backbone, and scores them | [PETase study](research/petase/README.md) |
| `proteinmpnn` | designs sequences for a backbone | [example](examples/proteinmpnn/README.md) |
| `esmfold`, `alphafold2`, `openfold3` | fold a sequence into a structure | [ESMFold](examples/esmfold/README.md) · [AlphaFold2](examples/alphafold2/README.md) · [OpenFold3](examples/openfold3/README.md) |
| `rfdiffusion`, `proteina` | design new backbones by diffusion | [RFdiffusion](examples/rfdiffusion/README.md) · [Proteina](examples/proteina/README.md) |
| `rosetta_relax` | relaxes a structure (PyRosetta: academic and non-profit use only) | [example](examples/rosetta_relax/README.md) |

Adding your own takes one small adapter: [CONTRIBUTING.md](CONTRIBUTING.md#2-adding-a-model-on-a-branch-or-fork), or with Claude Code the `/create-model-wrapper` skill.
**Examples** are in [`examples/`](examples/): each is a step-by-step run you can repeat. Full worked research studies are in [`research/`](research/): [stabilizing PETase](research/petase/README.md), and [can ESM-2 stand in for a measured ΔΔG?](research/esm2_ddg/README.md).

## Protops app and infrastructure can run anywhere

The same commands work in all setups; only where the **API**, the **catalog** and the **GPU runners** live changes.

![protops setups: local, remote SSH, cloud or custom](docs/setups_plot.jpg)



- **Local laptop:** everything on your own machine.
- **Remote PC (ssh):** a shared lab box with its own GPUs, reached over ssh.
- **Cloud:** rented cloud GPUs.
- **Custom setups:** for example: local runs with a cloud catalog shared by all users.

Help choosing: [choose where protops should run](docs/choose-your-setup.md#choose-your-setup).

## Where to read what

Start with the quickstart below, then follow the row that matches what you want to do.

| Page | Read it when you want to |
|---|---|
| [Choose your setup](docs/choose-your-setup.md) | decide where protops runs: laptop, lab box (a shared machine with GPUs that your lab owns, reached over SSH) or cloud |
| [Setup guides](docs/setup.md) | set up protops for laptop, lab box or cloud option step by step |
| [Tutorials](docs/tutorials.md) | learn by doing: a first run in each setup, a real model, your own protein |
| [How it works](docs/how-it-works.md) | understand the idea, the rules, the containers and the security model |
| Deep dives: [runs and runners](docs/deep-dives/runs-and-runners.md) · [AWS hub](docs/deep-dives/aws-hub.md) · [bleaching](docs/deep-dives/bleaching.md) | debug, review or change the internals |
| Reference: [CLI and scripts](docs/reference/scripts-and-cli.md) · [web UI](docs/reference/web-ui.md) · [HTTP API](docs/reference/catalog-api.md) · [DB tables](docs/db-tables.md) | look up a command, an endpoint or a column |
| [Development](docs/development.md) · [Project layout](docs/project-layout.md) | set up, test, build images, add a model |
| [models/README.md](models/README.md) · [adding a model](docs/workflows.md#6-add-a-model) | see which models exist, run one, or wrap a new protein model |

---

## Before you start: install the prerequisites (once per machine)

A fresh clone needs these on the machine. The commands are for Ubuntu; on other systems install the same tools your usual way.
Skip any line whose check already works.

| Need | Why | Check |
|---|---|---|
| `git`, `curl`, `openssl` | clone the repo; `protops up` makes secrets with `openssl` and polls the API with `curl` | `git --version && curl --version && openssl version` |
| Docker Engine + the compose plugin, your user in the `docker` group | everything runs in containers | `docker compose version && docker run --rm hello-world` |
| Python build libraries | `pyenv` compiles Python from source | (the `pyenv install` below fails without them) |
| `pyenv` with Python 3.11.7 | the version this repo pins in `.python-version` | `pyenv version` (from the repo folder) |
| `pipenv` | the `protops` command runs in this checkout's pipenv | `pipenv --version` |
| optional: NVIDIA driver + container toolkit | GPU runs only; the mock model needs neither | `docker run --rm --gpus all ubuntu nvidia-smi` |

```bash
# basic tools and the libraries Python is built from
sudo apt update
sudo apt install -y git curl openssl build-essential libssl-dev zlib1g-dev libbz2-dev libreadline-dev \
  libsqlite3-dev libffi-dev liblzma-dev tk-dev libncurses-dev

# Docker (or follow https://docs.docker.com/engine/install/ubuntu/ for Docker's own packages), then let your user use it
# without sudo; the group takes effect in a new login (or run `newgrp docker` in this terminal)
sudo apt install -y docker.io docker-compose-v2
sudo usermod -aG docker "$USER"
newgrp docker        # or log out and in again; `docker run --rm hello-world` must then work without sudo

# pyenv: installs into ~/.pyenv, then tells bash where it is, in every new terminal
# (pyenv's installer; rather not pipe a script into bash? `git clone https://github.com/pyenv/pyenv ~/.pyenv` is enough)
curl -fsSL https://pyenv.run | bash
cat >> ~/.bashrc <<'EOF'
export PYENV_ROOT="$HOME/.pyenv"
[ -d "$PYENV_ROOT/bin" ] && export PATH="$PYENV_ROOT/bin:$PATH"
eval "$(pyenv init - bash)"
EOF
exec bash

# the Python this repo pins (a few minutes: it compiles), and pipenv (apt: Ubuntu blocks `pip install --user`;
# for a newer pipenv: `sudo apt install -y pipx && pipx install pipenv`)
pyenv install -s 3.11.7
sudo apt install -y pipenv

# the repo itself
git clone https://github.com/oregev11/protops && cd protops
```

For GPUs, install the NVIDIA driver and the
[NVIDIA container toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
([GPUs in setup](docs/setup.md#a5-gpus-optional)).

## Quickstart

You need the [prerequisites](#before-you-start-install-the-prerequisites-once-per-machine) above, run from the repo folder.
These commands start Postgres and the API, create the schema, build the mock model (a fake model that does no machine learning, so it runs anywhere), run it once and open the web UI.
`scripts/up.sh` writes the settings `docker compose` needs (a secret that signs run tokens, the group that owns the Docker
socket, this machine's name) into `.env` once, so a new terminal needs nothing exported.

```bash
# install the Python tools into this checkout's pipenv environment (once)
pipenv install --dev

# put this checkout's bin/ folder on your PATH, so the `protops` command works from any folder, in every new terminal:
# the line is appended to ~/.bashrc (once; `exec bash` reloads it now). bin/protops runs the CLI of this checkout.
echo "export PATH=\"$PWD/bin:\$PATH\"" >> ~/.bashrc && exec bash

# start protops on this machine: writes the settings docker compose needs to .env (only if there is none), builds the API
# image, starts Postgres and the API, creates the database tables and waits until the API answers (progress goes to the screen).
# `protops up` is `scripts/up.sh` with the same flags (--lab, --gpus, --gpu-type)
protops up

# load the demo data (`protops seed` is `docker compose run --rm --build seed`)
protops seed

# build the mock model's image (`protops build` is scripts/build_model.sh: any model under models/)
protops build mock_model

# connect this terminal to the API, once: it is remembered for every new terminal
protops login --url http://localhost:8000

# queue a generate run with the mock model on the example sequences, and start a runner for it; it prints the run's
# number (RUN-3: the demo data already holds RUN-1 and RUN-2)
protops run submit --model mock-model --task generate --sequences tests/fixtures/example.fasta --start-runner

# block until it ends; use the number it printed
protops run wait RUN-3

# the catalog web UI: the demo data, the sequences your run made, and the run itself
protops dashboard --open                                # opens http://localhost:8000/ in your browser
```

`protops up` also stamps this checkout's commit into the protops image, so every run records which code made it; to rebuild
that image yourself, use `protops build runner` ([why](docs/development.md#docker-images-versioning-and-shipping)).

To remove everything again: `docker compose --profile models --profile dev down -v`
(see [Shutting everything down](docs/development.md#shutting-everything-down)).

protops can run in either of **three setups**: on your laptop (what you just started), on a shared **lab box** with its own
GPUs, or on rented **cloud** GPUs. The commands are the same in all three; only where the API lives changes.
Next: [choose where protops should run](docs/choose-your-setup.md#choose-your-setup), or go to [Tutorial 1](docs/tutorials.md#tutorial-1-your-first-run-on-your-laptop)
for the same run explained step by step.

---

## Common workflows

protops runs the usual protein-design workflows in a **controlled and versioned** way: every step is a run, the output of
one run feeds the next, and each run keeps its inputs, the cleaning (bleaching) that was applied, the model image and the
code commit that made it.

- **Design sequences for a backbone, then score them.** Give a structure, let a model design sequences for it, then score the designs.
- **Score a library of your own sequences and rank it.** No structure needed.
- **Repeat a result exactly.** Months later, on another machine, with the same inputs and the recorded model image.

**Any workflow, any model:** use any supported model on your data. If yours is missing, open an issue or add its adapter
(see [adding a model](docs/workflows.md#6-add-a-model)).

![Any workflow: a researcher or AI agent reviews and orchestrates protops runs: stabilization, scaffold generation, binder generation, structure prediction](docs/any-workflow.png)

The commands for each: [docs/workflows.md](docs/workflows.md). Walk-throughs with real data: [docs/tutorials.md](docs/tutorials.md).

---

## Agents integration

An agent (for example Claude Code) uses the same `protops` commands a person does, so its work is not lost in a chat:

- **Documented:** each run keeps its inputs, parameters, model, code commit and machine, and its results are saved next to it.
- **Versioned:** a run can be repeated exactly with the inputs and model image it recorded.
- **Monitored:** progress shows in any terminal and in the browser dashboard. An agent can wait for a run and learn if it succeeded.

**Using Claude Code?** Run the [`/research`](.claude/skills/research/SKILL.md) skill (for example `/research does model A beat B on my scaffold?`): it runs the question end to end with protops and leaves a numbered, re-runnable trail, one folder per question.

The agent loop, with commands: [docs/workflows.md](docs/workflows.md#4-let-an-agent-drive-it).

## For developers

```bash
pipenv install --dev                                                    # install the tools
pipenv run pre-commit install                                           # the fast unit suite runs on every commit
PYTHONPATH=src pipenv run pytest -q                                     # the full suite (about 10 min; needs a Postgres it can create a database on)
```

More in [Development](docs/development.md) and [scripts/README.md](scripts/README.md).

## Project status

| Area | What works today |
|---|---|
| Catalog | UniProt / PDB / FASTA / GenBank / CSV import and export, browse / filter / sort / SQL console, web UI, `SEQ-n` / `STR-n` / `RUN-n` handles |
| Models | the mock model, ESM-IF (generate + score) and ESM2 (score) as separate images, per-model bleaching, `/create-model-wrapper` for new ones |
| Running | `submit` only queues a run (GPU + shards); a **runner** you start runs its shards (K in parallel with `--n-parallel`) with the model next to itself on a leased GPU: on your laptop, on a lab box over SSH, or on cloud GPUs via SkyPilot (applied once to a real AWS account; `--spot` and multi-VM runs are unverified); a runners dashboard; reproducible runs |
| Not yet | queue management, run resume, reproducing a published stability/expression study |

Known gap: exact-content dedup on import (sequences by residues, structures by file hash).

## Releasing

**You do not need a published image.** `protops up` builds the platform image from the root [Dockerfile](Dockerfile) on your machine
(the quickstart above), and model images are always built locally: they bake in weights with their own licences and are never pushed.

A maintainer can also publish the platform image: pushing a tag `vX.Y.Z` builds `ghcr.io/<owner>/protops:X.Y.Z` (and `latest`) with its
OCI labels ([workflow](.github/workflows/release.yml)). That job runs **only where the repository variable `PUBLISH_IMAGE` is `true`**
(Settings > Secrets and variables > Actions > Variables); without it the tag run finishes with the image job *skipped*, which is the
default. After the first publish, make the GHCR package public (Packages > protops > Package settings), or `docker pull` is denied to
everyone logged out. Check with `docker logout ghcr.io && docker pull ghcr.io/<owner>/protops:X.Y.Z`.

```bash
scripts/release.sh v0.1.0 --dry-run        # checks main, a clean tree, green CI; changes nothing
scripts/release.sh v0.1.0 --notes NOTES.md   # tags (the notes become the tag's annotation) and pushes; add --skip-ci-check only after a local full-suite run
docker run --rm --env-file .env ghcr.io/<owner>/protops:0.1.0 migrate   # only once an image is published: a lab admin, no clone needed
```

## License

[MIT](LICENSE) for the protops code and docs. Model code and weights fetched by `models/*/Dockerfile` keep their own licences. Some are restricted: **`rosetta_relax` (Rosetta / PyRosetta) is free for academic and non-profit use only; commercial users need a Rosetta license**, so you build that image yourself and must not push it to a public registry ([details](models/rosetta_relax/README.md), [all model licences](docs/model-licences.md), [third-party licences](docs/third-party-licences.md)).

Before deploying anywhere new, run the [config audit](docs/config-audit.md): every setting is an environment variable and nothing location-specific or secret is in the tree.

## Contributing

Fork to first run to your own model: [CONTRIBUTING.md](CONTRIBUTING.md). Model licences: [docs/model-licences.md](docs/model-licences.md); other third-party licences: [docs/third-party-licences.md](docs/third-party-licences.md).
Pull requests are reviewed and merged here. Bugs and ideas go in [issues](https://github.com/oregev11/protops/issues).

- pytest only. New code lands with its `tests/<module>/test_*.py` counterpart in the same commit.
- One branch per change, one PR per branch.
