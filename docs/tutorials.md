# Tutorials

**[protops](../README.md)** › **[Docs](README.md)** › Tutorials

Each tutorial is a complete walk-through you can follow in order. The first three do the same small job in each setup,
so you can compare them: **score 8 sequences of the protein crambin with the real model ESM-IF** (how well does each
sequence fit crambin's 3D backbone?). The last one uses your own data, on your laptop.

| Tutorial | Setup | What you do | Time |
|---|---|---|---|
| [1. Your first run, on your laptop](#tutorial-1-your-first-run-on-your-laptop) | local | score 8 crambin sequences with ESM-IF | 5 min + one image build |
| [2. Your first run, on a lab box](#tutorial-2-your-first-run-on-a-lab-box) | lab box | ship images over ssh, run on the box, close the laptop | 15 min + the image transfer |
| [3. Your first run, in the cloud](#tutorial-3-your-first-run-in-the-cloud) | cloud | push a model to your registry, rent a VM for a run | 20 min, cents |
| [4. Your own protein](#tutorial-4-your-own-protein-from-genbank--pdb-to-scored-designs) | local | GenBank + PDB to designed and scored sequences | 10 min |

There are also worked research examples: [stabilize PETase](../research/petase/README.md) and [ESM-2 vs measured ΔΔG](../research/esm2_ddg/README.md).

**Setup is not repeated here.** Each tutorial starts with a **Before you start** line: the part of [docs/setup.md](setup.md) to finish
first (local: part A; lab box: part B; cloud: part C). Then the tutorial only runs protops.

**How to read the commands.** A command you type is in a grey block. Lines starting with `#` are comments: they say what
the command does or what it prints, and you do not type them. `RUN-1` is the number the run was given when you
submitted it; use the number you were shown (the first run in a fresh database is `RUN-1`, the next `RUN-2`, and so on).

**A model container serves one run.** When a tutorial starts a model container itself (Tutorial 4), restart it between runs.
protops never stops a container it did not start.

### Tutorial 1: your first run, on your laptop

**You will:** score 8 sequences of crambin (a 46-residue plant protein) with ESM-IF: the wild type and 7 single-residue
changes. ESM-IF reads crambin's 3D structure and says how well each sequence fits it.
**Before you start:** [setup A](setup.md#a-local-setup), steps [A.1](setup.md#a1-start-postgres-and-the-api-and-create-the-schema) (start the stack), [A.2](setup.md#a2-build-the-images) (build the runner image; the `mock_model` there is for checking the setup, skip it here) and [A.3](setup.md#a3-connect-the-cli-to-the-api-once) (connect the CLI).
**Cost:** nothing. **Time:** 5 minutes, plus the one-time image build below (about 8 minutes: it downloads PyTorch and the model's weights).

ESM-IF runs on a CPU, so no GPU is needed. The inputs are two files in this repo: `tests/fixtures/crambin_8.fasta` (the 8
sequences; each header says what changed, e.g. `I34D` = residue 34 isoleucine to aspartate) and
`tests/protops_catalog/fixtures/pdb_1CRN.pdb` (crambin's structure).

```
 protops CLI ──► API ──► Postgres + ./data/storage
                  │
                  └── starts a runner container ──► starts the model container ──► results back through the API
```

**0. Build the model image (once).** `esm_if` is the folder `models/esm_if/`; the image it makes is called `esm-if`
([why](setup.md#a2-build-the-images)).

```bash
protops build esm_if              # builds the PyTorch base first if it is missing, then ESM-IF with its weights baked in
```

**1. Score.** `submit` queues the run; `--start-runner` also asks the API to start a runner for it. The two input files are
imported into the catalog on the way (the sequences become `SEQ-n`, the structure `STR-n`).

```bash
# queue a score run: ESM-IF scores the 8 sequences against crambin chain A, and start a runner for it
protops run submit --model esm-if --task score \
        --sequences tests/fixtures/crambin_8.fasta \
        --structures tests/protops_catalog/fixtures/pdb_1CRN.pdb --param chain=A --start-runner
```

It prints the run's number and the runner that started:

```
RUN-1  7c9e9039-c3c4-4c26-95b2-aadd02643cb4
RNR-1 started (local, protops-runner-RUN-1-a2a89a) for RUN-1
```

**2. Wait for it, then read the result.** The first run takes about a minute, most of it the model container starting.

```bash
protops run wait RUN-1                                    # blocks until the run ends; prints "RUN-1 succeeded — 8 produced"
protops run result RUN-1 --format csv --out scores.csv    # one row per sequence: esm_if_ll and esm_if_perplexity, saved to a file
```

`esm_if_ll` is the mean log-likelihood of the sequence given the backbone (higher fits better); `esm_if_perplexity` is its
exponent (lower fits better). What we got, in the order of the FASTA file:

| Sequence | Change | `esm_if_perplexity` |
|---|---|---|
| wild type | none | 3.50 |
| I7V | conservative, buried | 3.41 |
| S11T | conservative, surface | 3.48 |
| L18A | smaller core residue | 3.66 |
| I34D | core hydrophobic to charged | 4.03 |
| C3S | breaks a disulfide | 4.64 |
| P19G | proline to glycine | 3.69 |
| Y29A | aromatic to alanine | 3.27 |

The scores are a hint, not a verdict: the model prefers the conservative changes and dislikes the drastic ones (`C3S`, `I34D`),
but it also likes `Y29A`, so do not read a single score as the truth.

**4. Look around.**

```bash
protops run list                  # every run: number, status, task, model, when
protops run status RUN-1          # progress, the bleaching recipe that cleaned the inputs, which runner did it
protops run logs RUN-1            # the runner's and the model's own output, merged by time
protops dashboard --open          # the web UI: Workloads, the tables, a SQL console, and each run's page with downloads
```

Each run also leaves a live HTML report and a log in `./data/storage/runs/RUN-n/`. Open the newest report with
`xdg-open ./data/storage/runs/RUN-1/report.html`.

The same results are in the database. To read them with SQL:

```bash
# ask the database directly (psql inside the Postgres container)
docker compose exec postgres psql -U postgres -d protops -c \
  "SELECT 'SEQ-' || s.handle AS seq, s.sequence, sc.metric, sc.value
     FROM scores sc JOIN sequences s ON s.id = sc.sequence_id
     JOIN runs r ON r.id = sc.run_id WHERE 'RUN-' || r.handle = 'RUN-1' ORDER BY s.handle, sc.metric;"
```

**Two ways to start the runner.** `--start-runner` does both steps at once. To separate them (queue now, run later):
`protops run submit …` (nothing starts, nothing costs), then `protops runner start --run RUN-2` when you want it to run, or
`protops runner run --run RUN-2` to serve it in your terminal until it is done.

**Using a model that is already running.** `--model-endpoint http://localhost:8101` instead of `--model …` points a run at a
container you started yourself (`docker run -d -p 8101:8000 protops-model-esm-if:latest`). Tutorial 4 does that.

**5. Clean up.** `docker compose --profile models --profile dev down -v && rm -rf ./data/storage` removes the containers, the database
and the stored files (`down -v` alone keeps `./data/storage`, so the old runs' files stay next to your new ones)
([Shutting everything down](development.md#shutting-everything-down)). To keep the data and only stop: `docker compose stop`.

### Tutorial 2: your first run on a lab box

**You will:** run on a shared Linux machine with Docker (and, if it has them, GPUs) from your laptop, and close the laptop
while it works. **Before you start:** [setup B](setup.md#b-lab-box-setup): an admin has set up the box ([B.1](setup.md#b1-on-the-box-once-admin)),
and you have connected your laptop ([B.2](setup.md#b2-on-each-laptop-once)) and put the runner image on the box ([B.3](setup.md#b3-put-the-images-on-the-box)).
This tutorial scores with **ESM-IF** (as Tutorial 1), so the box needs its image too: build it and send it over ssh, once
(a few GB, so it takes a while):

```bash
protops build esm_if                                  # on your laptop: the model image protops-model-esm-if
protops images push esm-if --to ssh:alice@lab-1        # afterwards `--model esm-if` finds it on the box
```

**Cost:** nothing extra. **Time:** 15 minutes.

```
 your laptop                          the lab box (lab-1)
 ┌─────────────┐   http :8000         ┌─────────────────────────────────────┐
 │ protops CLI │ ───────────────────► │ API ─► Postgres, storage            │
 └─────────────┘                      │  └─► runner containers ─► model     │
        │  ssh (images only)          │        (use the box's GPUs)         │
        └───────────────────────────► │ docker load                         │
                                      └─────────────────────────────────────┘
```

**1. Queue a run and start its runners.** `--shards 4` splits the work into four pieces that runners take in turn.

```bash
# queue a run split into 4 shards (slices of work), so 2 runners can share it: ESM-IF scores the 8 crambin sequences against its structure
protops run submit --model esm-if --task score \
        --sequences tests/fixtures/crambin_8.fasta \
        --structures tests/protops_catalog/fixtures/pdb_1CRN.pdb --param chain=A --shards 4
protops runner start --run RUN-1 --n-parallel 2     # the API starts 2 runners on the box and waits until they register
```

On a box with GPUs add `--gpu any` (or a type, such as `--gpu A10G`) to `submit`. A run that asks for a GPU the box does not
have is refused, and the message names the difference. If the GPUs are busy with someone else's runner, add `--wait 30m` to
`runner start` to queue behind them.

**2. Close the laptop if you like.** Later, from any terminal with the two variables set:

```bash
protops run status RUN-1            # queued, running or succeeded; each shard and who runs it
# download the scores as CSV
protops run result RUN-1 --format csv
protops dashboard                   # the web UI's address ($PROTOPS_API_URL/): Workloads shows the box's GPUs and who holds them
```

`protops run shell RUN-1` opens a shell inside the run's model container, so run it **on the box** (`ssh lab-1`, then the
same command). From a laptop it tells you where the run is.

Problems and their fixes are in [setup B.6](setup.md#b6-when-something-refuses); a check you can run is in
[setup B.5](setup.md#b5-check-it-works).

### Tutorial 3: your first run in the cloud

**You will:** let the API rent a GPU VM for one run. It is deleted when the run ends. **Before you start:** [setup C](setup.md#c-cloud-setup-aws):
the hub exists ([C.1](setup.md#c1-create-the-hub-once-admin)), GPU quota is approved ([C.0](setup.md#c0-prerequisites-once), it can take days),
you have connected your terminal ([C.2](setup.md#c2-connect-your-terminal-once)) and pushed the model image
([C.2.1](setup.md#c21-put-a-model-image-in-ecr-once-per-model); setup pushes the mock model, this tutorial scores with **ESM-IF** as Tutorial 1 does, so push that one:
`protops build esm_if`, then `protops images push esm-if`, several GB, minutes). **Cost:** a few cents for the VMs of this run (the hub itself costs
money while it exists; see [What it costs](deep-dives/aws-hub.md#what-it-costs)). **Time:** about 15 minutes, most of it waiting for the VM.

```
 your laptop                 AWS
 ┌─────────────┐  https      ┌───────────┐       ┌────────────────────────────┐
 │ protops CLI │ ──────────► │ API host  │ ────► │ SkyPilot rents GPU VMs     │
 └─────────────┘             │ (Caddy)   │       │ each VM: runner + model    │
        │                    └─────┬─────┘       └─────────────┬──────────────┘
        │ docker push              │ RDS (database), S3        │ pull the images
        │                          ▼                           ▼
        └──────────────────►  ECR (image registry) ◄───────────┘
```

**1. Queue the run.** It rents nothing yet.

```bash
# queue a run with the newest push of that model (latest); nothing is rented yet, a warning says if the image is missing
protops run submit --model esm-if --task score --sequences tests/fixtures/crambin_8.fasta \
        --structures tests/protops_catalog/fixtures/pdb_1CRN.pdb --param chain=A --gpu T4 --shards 1
```

**2. Start the VM.** The API rents one GPU VM. `--max-lifetime 1h` makes it stop itself after an hour, whatever happens.
The command waits until the VM has started and its runner has registered, then prints `RNR-n started (skypilot, …)`: allow
**4 to 6 minutes** (the first time it also creates a small helper VM for SkyPilot). The run itself then takes seconds, and the
whole thing costs a few cents.

```bash
# the API rents one GPU VM for this run
protops runner start --run RUN-1 --n-parallel 1 --max-lifetime 1h
protops runners list --run RUN-1 --alive      # the VM, once it has registered
protops run wait RUN-1                        # blocks until the run ends
# download the scores as CSV
protops run result RUN-1 --format csv
```

This run was made when the ESM-IF image had a CPU-only PyTorch, so the T4 sat idle and the model computed on the VM's CPU
cores (8 sequences still take seconds); the image can use the T4, which this tutorial has not re-run. What the tutorial shows is the cloud path (push, rent, run, delete), not GPU speed.

Why one VM and no `--spot`: a **new AWS account** may rent 4 on-demand GPU vCPUs and **no spot** ones, which is exactly one
`g4dn.xlarge` (a T4). This is the run that was verified on AWS. With more quota you scale up the same way: `--shards 4` at
submit, `--n-parallel 2` here (two VMs), and `--spot` for cheaper VMs that AWS may take back (the run is built to survive a
lost VM, but that path has not been run on AWS yet). Check your quota in
[setup C.0](setup.md#c0-prerequisites-once). A start that asks for more VMs than the hub's limit (`max_nodes`) is refused
with HTTP 409, and nothing is rented. If a run looks stuck, [setup C.3.1](setup.md#c31-when-a-run-seems-stuck-look-inside-the-api-host)
shows how to look inside.

**3. Stop the spending.** You can close the laptop at any time; the VMs keep working and stop at `--max-lifetime`. To stop a
run and its VMs now: `protops run cancel RUN-1`. The web UI (`$PROTOPS_API_URL/`) shows this month's estimated spend and the
VMs that are rented.

When you are done with the whole hub, [setup C.6](setup.md#c6-tear-it-all-down) tears it down so it stops costing money.

### Tutorial 4: your own protein, from GenBank + PDB to scored designs

You found a protein on NCBI and its structure on PDB, and you want new
sequences designed for that structure, scored against it, next to the
natural sequence's score. This walkthrough does that for **human hemoglobin
alpha**: the sequence from GenBank (`4HHB_A`), the structure from PDB (`4HHB`),
designs and scores from [ESM-IF](../models/esm_if/README.md) on CPU (no cloud,
no GPU). Each step says what you should see.

```mermaid
flowchart LR
    %% INPUT
    NCBI["NCBI GenBank<br/>4HHB_A.gp"]
    RCSB["RCSB PDB<br/>4HHB.pdb"]

    %% APPLICATION
    subgraph CLI["protops CLI"]
        SeqImp["sequences import"]
        StrImp["structures import"]
        Gen["run submit<br/>task generate"]
        Score["run submit<br/>task score"]
    end
    ESMIF["ESM-IF :8103"]

    %% DATA
    DB[("protops-db<br/>SEQ-n · STR-n · RUN-n")]

    %% FLOW
    NCBI --> SeqImp --> DB
    RCSB --> StrImp --> DB
    DB --> Gen --> ESMIF
    ESMIF -->|designs| DB
    DB --> Score --> ESMIF
    ESMIF -->|scores| DB

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    class SeqImp,StrImp,Gen,Score,ESMIF app
    class DB data
    class NCBI,RCSB external
```

**1. Start ESM-IF.** (**Before you start:** [setup A](setup.md#a-local-setup), [A.1](setup.md#a1-start-postgres-and-the-api-and-create-the-schema)–[A.3](setup.md#a3-connect-the-cli-to-the-api-once).)

```bash
# build the ESM-IF image only if it is not already there
docker image inspect protops-model-esm-if:latest >/dev/null 2>&1 \
  || protops build esm_if                                          # once: ~6 GB of images (the torch base is built first)
# (re)start the ESM-IF container on port 8103
docker rm -f protops-esm-if 2>/dev/null; docker run -d --name protops-esm-if -p 8103:8000 protops-model-esm-if:latest
until curl -sf localhost:8103/health; do sleep 1; done; echo " ESM-IF is up"   # ~10 s: weights load first
```

**2. Download the sequence and the structure.** Two plain downloads into
`./data/walkthrough/`, so you can open the files and re-run offline:

```bash
# a folder for the downloaded files
mkdir -p data/walkthrough
# download the hemoglobin chain A sequence (GenBank format) from NCBI
curl -sf -o data/walkthrough/4HHB_A.gp \
  "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=protein&id=4HHB_A&rettype=gp&retmode=text"
# download its crystal structure (PDB format) from RCSB
curl -sf -o data/walkthrough/4HHB.pdb https://files.rcsb.org/download/4HHB.pdb
head -2 data/walkthrough/4HHB_A.gp       # LOCUS 4HHB_A 141 aa ... / DEFINITION Chain A, Hemoglobin subunit alpha.
```

`4HHB_A` is NCBI's protein (GenPept) record for chain A of the crystal
structure, so its 141 residues match the chain exactly, which ESM-IF's
scoring requires.

> [!NOTE]
> **Why not `NP_000508`?** The RefSeq record for the same protein has 142
> residues: it includes the initiator methionine, which the crystal chain
> doesn't. It imports fine, but ESM-IF refuses to score it against this
> backbone ("the sequence has 142 residues, the backbone 141: they must
> match"). Use a record that matches the chain you score against.

**3. Import them into the catalog.**

```bash
# put the sequence in the catalog; it prints its number, SEQ-n
protops sequences import data/walkthrough/4HHB_A.gp
#   SEQ-1      141 aa  Homo sapiens
#   imported 1 sequence (genbank)
protops structures import data/walkthrough/4HHB.pdb
#   STR-1  the crystal structure of human deoxyhaemoglobin at 1.74 angstroms resolution
#     chain A:  141 residues     (alpha; B and D are beta, C is the second alpha)
#     chain B:  146 residues  ...
```

The numbers (`SEQ-1`, `STR-1`) are the ones the catalog gave these records. In a database that already holds data (the
Quickstart adds demo data) yours are higher: use the numbers you were shown in the commands below.

The sequence keeps its organism and GenBank features. See them at
`http://localhost:8000/#/tables/public/sequences` (click its `hid`). The UI's
**Tools → Import** page does the same from the browser, for sequences and for
structures: the API and the CLI share one store, so a `STR-n` uploaded
there works as `--structures` in a run you start from the shell.

**4. Generate: ESM-IF designs 5 new sequences for chain A.**

```bash
# generate 5 new sequences for the structure (chain A)
protops run submit --model-endpoint http://localhost:8103 --task generate \
        --structures STR-1 --param chain=A --param num_samples=5 --param seed=0 --start-runner
protops run wait RUN-1                   # RUN-1 succeeded — 5 produced (~1-2 min on CPU)
protops run result RUN-1                 # 5 designs (FASTA), 141 residues each
```

Bleaching runs first: ESM-IF's recipe keeps the protein chains and drops
waters and ligands. `./data/storage/runs/RUN-1/log.txt` lists what it
removed: `removed 221 HOH`, `removed 4 HEM, 2 PO4`.

**5. Score the designs and the natural sequence against the same chain.**
A model container serves one run, so restart it between runs:

```bash
# restart the model container: it serves one run at a time
docker restart protops-esm-if >/dev/null && until curl -sf localhost:8103/health; do sleep 1; done
# score against the same structure (N sequences x 1 structure)
protops run submit --model-endpoint http://localhost:8103 --task score \
        --sequences RUN-1 --structures STR-1 --param chain=A --start-runner        # RUN-2: the 5 designs x 1 structure
# block until the run ends
protops run wait RUN-2

# restart the model container: it serves one run at a time
docker restart protops-esm-if >/dev/null && until curl -sf localhost:8103/health; do sleep 1; done
# score against the same structure (N sequences x 1 structure)
protops run submit --model-endpoint http://localhost:8103 --task score \
        --sequences SEQ-1 --structures STR-1 --param chain=A --start-runner        # RUN-3: the GenBank sequence
# block until the run ends
protops run wait RUN-3
```

**6. Compare.** `esm_if_ll` is the mean log-likelihood of the sequence
given the backbone (higher fits better). `esm_if_perplexity` is its
exponent (lower fits better).

```bash
protops run result RUN-3 --format csv       # the natural sequence
protops run result RUN-2 --format csv       # the 5 designs
xdg-open ./data/storage/runs/RUN-3/report.html   # the native sequence's report; every run has one
```

What we got (seed 0): the natural sequence scores perplexity **3.84**; the
5 designs land between **3.88 and 4.99**. They're sampled at the default
`temperature=1.0`, so they're diverse rather than the model's best guess.
Run step 4 again with `--param temperature=0.1` and the designs score about
**2.0**, a better fit to this backbone than the natural sequence (which
evolution shaped for more than fold fit: function, binding the other
subunits, the heme).

**7. Where a design came from.** Every output carries `run_id` and `input_item_id`:
the run that made it and the input item (`IPT-n`) it was produced for. That
item's `run_input_parts` are its lineage — here the backbone it was designed
for, since inverse folding starts from a structure. `protops run result --format csv`
shows this as the `parents` column; in SQL it is one join:

```bash
# ask the database directly (psql inside the Postgres container)
docker compose exec postgres psql -U postgres -d protops -c \
  "SELECT s.hid AS design, g.hid AS made_by, i.hid AS input, st.hid AS from_structure,
          sc.metric, round(sc.value::numeric, 3) AS value
     FROM sequences s JOIN runs g ON g.id = s.run_id
     JOIN run_inputs i ON i.id = s.input_item_id
     JOIN run_input_parts p ON p.input_id = i.id AND p.input_type = 'structure'
     JOIN structures st ON st.id = p.ref_id
     JOIN scores sc ON sc.sequence_id = s.id AND sc.structure_id = st.id
    WHERE g.hid = 'RUN-1' ORDER BY s.handle, sc.metric;"
```

**8. Tear down.** `docker rm -f protops-esm-if`, then
[Shutting everything down](development.md#shutting-everything-down).

---

