# Research: stabilizing a PET-degrading enzyme with protein language models, step by step

## Purpose of this example

**The question.** PETase is an enzyme that breaks down PET plastic, but it unfolds at a temperature too low to work well
on real PET. Researchers have already made it more stable by hand. If a protein language model has to rank candidate
redesigns, do its scores say anything about stability? This example asks that question with two models, **ESM-IF**
(proposes new sequences for a known backbone) and **ESM-2** (scores how natural a sequence looks), and it checks the
scores against variants whose real behaviour was measured in the lab (the **controls**).

**What the example is for.** It is a complete, real research question run with protops, so you can see what protops
gives you on a project and copy the pattern for your own protein:

- every step is a recorded run (inputs, parameters, model, code version), and the results land in one catalog;
- sequences come from one model and are scored by two others, and the outputs of one run feed the next;
- known results are mixed in as controls, so a score is read against something real;
- the end product is one CSV of all scores, a notebook, and a short write-up ([REPORT.md](REPORT.md)).

**What it is not.** It does not show that these models can *discover* which residues to mutate (we pick the region
from the literature and tell the model), and the scores are not stability measurements. The report says what the
numbers do and do not tell you.

**What you do.** You run the whole thing yourself, one step at a time, on a laptop CPU, for $0, in about 40 minutes
(most of it waiting for models). Every step says what you type, what it does and why, and what you should see. At
the end you will have taken a protein with a known structure, chosen the region to redesign from the literature,
had ESM-IF sample that region, and had ESM-2 and ESM-IF score the samples next to the controls.

**Just want the answer?** Read [REPORT.md](REPORT.md) first (a few minutes); the steps below reproduce it.

| Step | You do | Time |
|---|---|---|
| [0](#step-0--the-shell) · [1](#step-1--start-protops) | shell, database, API, model images | ≈ 3 min (first time ≈ 8) |
| [2](#step-2--get-the-structure) · [3](#step-3--the-controls-the-papers-mutants) · [4](#step-4--import-both-into-the-catalog) | structure, known mutants, import | ≈ 2 min |
| [5](#step-5--choose-the-region-from-the-papers) | decide where to design | reading |
| [6](#step-6--sample-the-region-with-esm-if) | **ESM-IF** samples 50 designs | ≈ 5–10 min |
| [7](#step-7--score-with-esm-2) | **ESM-2** scores | ≈ 3 min |
| [8](#step-8--all-scores-in-one-csv) | **ESM-IF** scores too, **one CSV of all scores** | ≈ 15 min |
| [9](#step-9--everything-else-one-notebook) · [10](#step-10--clean-up) | the notebook, clean up | ≈ 5 min |

```mermaid
flowchart LR
    %% INPUT
    Papers["📚 3 papers<br/>14 positions"]
    PDB["☁️ RCSB 5XJH<br/>wild-type structure"]

    %% APPLICATION
    subgraph Protops["protops (local, CPU)"]
        Gen["⚙️ step 6 · ESM-IF generate<br/>design_positions = 14 residues"]
        S2["⚙️ step 7 · ESM-2 score<br/>all designs + controls"]
        SIF["⚙️ step 8 · ESM-IF score<br/>all designs + controls"]
        CSV["📊 step 8 · scores_csv.py → scores.csv"]
        NB["📓 step 9 · eda_and_analysis.ipynb"]
    end

    %% DATA
    Controls[("🧪 step 3 · controls.fasta<br/>wild type + 3 stabilized + 21 less-stable")]

    %% FLOW
    Papers --> Gen
    PDB --> Gen
    PDB --> Controls
    Gen -->|N designs| S2
    Controls --> S2
    Gen --> SIF
    Controls --> SIF
    S2 --> CSV
    SIF --> CSV
    CSV --> NB

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    class Gen,S2,SIF,CSV,NB app
    class Controls data
    class Papers,PDB external
```

## The story

*Ideonella sakaiensis* PETase (IsPETase) eats PET plastic, but it unfolds at about 49 °C, and PET only softens enough
to be attacked well above that. "Make it more stable" is therefore a real, published goal, and three papers did it
with a handful of point mutations each. We use their work to decide **where** to look, and let the models propose
**what** to put there.

| Variant | Substitutions (the papers' numbering) | Tm gain | Paper |
|---|---|---|---|
| **ThermoPETase** | S121E · D186H · R280A | +8.8 °C | Son et al. 2019, *ACS Catal.* 9:3519 |
| **DuraPETase** | L117F · Q119Y · T140D · W159H · G165A · I168R · A180I · S188Q · S214H · R280A | +31 °C | Cui et al. 2021, *ACS Catal.* |
| **FAST-PETase** | ThermoPETase + R224Q · N233K | +22 °C | Lu et al. 2022, *Nature* 604:662 |

**Reported as less stable.** A calibration set needs losers too. Neither source gives a ΔTm against the wild type
in the text we could read, so the two variants are "worse than the improved parent they were built from", not proven
worse than the wild type. The 19 single mutants come from the supporting information of Cui et al. 2021 (GRAPE), with
the SI's reason for each; their numbers are the 5XJH numbers (the wild-type letter at all 19 positions was checked
against the structure). **One table, 21 controls:**

| Substitutions | Count | Why it is less stable | Source |
|---|---|---|---|
| **ThermoPETase + N246D**: S121E · D186H · N246D · R280A | 1 variant | "significantly decreased activity and thermostability" vs ThermoPETase | Son et al. 2020, as cited in the review [Current advances in the structural biology and molecular engineering of PETase](https://pmc.ncbi.nlm.nih.gov/articles/PMC10546322/) |
| **GRAPE triple**: S214H · D186H · I168R | 1 variant | "stability dramatically decreased"; adding D186H to the intermediate DuraPETase designs left them "highly impaired" | Cui et al. 2021 preprint, [bioRxiv 10.1101/787069](https://www.biorxiv.org/content/10.1101/787069v1.full) |
| E44K · R153V · K252A · K252L · D263T · D263H · D263F · D263Y · R267D · D283M | 10 singles | salt-bridge interactions broken by the mutation | Cui et al. 2021, SI |
| V84S · F229Y · G254T · W257Y | 4 singles | unsatisfied H-bond donors and acceptors created | Cui et al. 2021, SI |
| A65G · G79P · S121P · S122P · A202G | 5 singles | a proline/glycine introduced inside an α-helix or β-sheet | Cui et al. 2021, SI |

The SI gives no ΔTm in the table we used, and a single substitution changes 1 of 263 residues, so expect **tiny**
score differences for these (that is why the notebook shows a `Δ vs wild type` column). Note `S121P`: position 121 is
also where ThermoPETase *gains* stability (`S121E`), so the same site can go either way, depending on what you put there.

(Also reported: a DuraPETase-background `H214S` "decreased stability at 60 °C", Liu et al. 2022. Its exact construct
is not given in the text I could read, so it is not included.)

The structure is **PDB 5XJH**: wild-type IsPETase, chain A, 1.54 Å resolution, no ligands (Joo et al. 2018,
*Nat. Commun.*).

> **What this example is, and is not.** The region is taken *from* the known mutants, so the example does **not**
> show that ESM-IF can *discover* where to mutate; we tell it. It shows the workflow (literature → region → sample →
> score → one CSV → notebook) and what each score does and does not tell you. The known mutants are **controls**: sequences whose
> real-world behaviour we know, used to calibrate the scores.

**You need:** Docker, a clone of this repo with `pipenv install --dev` done, about 3 GB of disk (two model images),
and ports **5544** and **8000** free. The example runs its **own** Postgres and API in a separate compose project,
so a dev database is never touched (stop a dev stack first if one is up).

---

## Step 0 · The shell

Once per terminal, from the repo root, with `bin/` on your `PATH` so the `protops` command works ([setup, section 0](../../docs/setup.md)).
`COMPOSE_PROJECT_NAME` gives this example its own containers and database volume; `PROTOPS_ENV_FILE` gives it its own
`protops login`, so your other API login is left alone.

```bash
export COMPOSE_PROJECT_NAME=protops-petase                # own containers + database volume
export PROTOPS_ENV_FILE=$PWD/data/petase/login.env        # this terminal's `protops login` goes here, not to ~/.config/protops/env
mkdir -p data/petase data/storage
```

## Step 1 · Start protops

Three things: the database, the API (the one component that touches the database and storage), and the two model
images (ESM-IF to design, ESM-2 to score). The models run later, each in its own container, started for you by a
*runner*. The first build downloads the weights (≈ 5 min); later runs reuse the images.

```bash
protops up                                                # writes .env once, builds + starts Postgres (:5544) and the API + web UI (:8000), creates the tables
protops login --url http://localhost:8000                 # this example's own login (the file above)
protops build runner                                      # the runner image, protops:latest
protops build esm_if && protops build esm2            # the first one builds the torch base if it is missing
curl -s localhost:8000/api/health                         # {"status":"ok"}
```

*You should see* `{"status":"ok"}`, and the two images in `docker image ls | grep protops-model`:
`protops-model-esm-if` and `protops-model-esm2`. Open <http://localhost:8000> to see the (still empty) tables.

## Step 2 · Get the structure

```bash
curl -sf -o data/petase/5XJH.pdb https://files.rcsb.org/download/5XJH.pdb
grep -E "^(TITLE|REMARK   2 RESOLUTION)" data/petase/5XJH.pdb
awk '$1=="ATOM" && $3=="CA" {n++; if (n==1) first=$6; last=$6} END {print n " residues, numbered " first ".." last}' data/petase/5XJH.pdb
```

*You should see* the title (`CRYSTAL STRUCTURE OF PETASE FROM IDEONELLA SAKAIENSIS`), the resolution (1.54), and
`263 residues, numbered 30..292`. **Remember the numbering**: the chain starts at 30, not 1, and it is the same
numbering the papers use ("S121" is residue 121 of this file, not the 121st residue). That is what lets us point at
positions straight from the literature.

## Step 3 · The controls: the papers' mutants

We want the wild type, the three published stabilized variants the two reported-less-stable ones and the 19 destabilizing singles as sequences, so that later we can see where known-good
(and known-bad) sequences land among the designs. `make_controls.py` reads the wild type off the structure and applies
each paper's substitutions. For each one it **checks that the residue there really is the one the paper names**; if
not, it stops. That check caught two typos while this page was written (`L17F` is `L117F`; `A214H` is `S214H`), so a
numbering mistake cannot slip through unnoticed.

```bash
python3 -I research/petase/make_controls.py data/petase/5XJH.pdb > data/petase/controls.fasta
grep ">" data/petase/controls.fasta
```

*You should see:*

```
>wild_type 5XJH chain A, 263 aa
>ThermoPETase S121E D186H R280A
>DuraPETase L117F Q119Y T140D W159H G165A I168R A180I S188Q S214H R280A
>FAST-PETase S121E D186H R280A R224Q N233K
>ThermoPETase+N246D S121E D186H R280A N246D
>GRAPE-S214H-D186H-I168R S214H D186H I168R
>E44K destabilizing: salt bridge broken
 … 18 more single-point records, one per mutation in the table above (E44K … A202G)
```

## Step 4 · Import both into the catalog

protops keeps structures and sequences in a catalog and refers to them by short handles (`STR-1`, `SEQ-1`, …).

```bash
STR=$(protops structures import data/petase/5XJH.pdb | awk 'NR==1 {print $1}'); echo $STR
protops sequences import data/petase/controls.fasta
```

*You should see* `STR-1`, and `imported 25 sequences (fasta)` after a list of 263-aa `SEQ-n` lines. (`protops
structures import` also prints "chain A: 300 residues": it counts the whole construct, including the expression tag
the crystal did not resolve; the model uses the 263 residues that have coordinates.) Browse them at
<http://localhost:8000/#/tables/public/sequences>.

## Step 5 · Choose the region from the papers

The design region is the **union of every position the three papers mutated**: 14 of the 263 residues.

```bash
REGION=117,119,121,140,159,165,168,180,186,188,214,224,233,280
```

Everything else (249 residues) will keep the amino acid it has in 5XJH. This is what the `design_positions`
parameter of the ESM-IF wrapper does: it hands the model the backbone **and** the fixed residues, and the model fills
in only the free positions. Without it, ESM-IF redesigns the whole chain and almost every residue changes.

## Step 6 · Sample the region with ESM-IF

ESM-IF ("inverse folding") reads a backbone and proposes sequences that would fold into it. Here the backbone is
5XJH, and 249 of the 263 residues are held fixed.

```bash
GEN=$(protops run submit --model esm-if --task generate --structures $STR \
        --param chain=A --param num_samples=50 --param seed=1 --param design_positions=$REGION \
        --start-runner | awk '/^RUN-/ {print $1}'); echo $GEN
protops run wait $GEN                                      # blocks until it ends; exit 0 = succeeded
protops run status $GEN
```

What each part does: `run submit` records the job; `--start-runner` starts a *runner* container that starts the ESM-IF
container next to itself, feeds it the (cleaned) structure, and sends the results back to the API. `seed=1` makes
the samples reproducible. Watch it in <http://localhost:8000/#/tables/public/runs>, or open the web UI with `protops dashboard --open`
(the last line of `run status` is this run's own page).

*You should see* `RUN-1 succeeded — 50 produced` and, in `run status`, `bleaching: keep_chains → first_altloc →
drop_water → …` (protops cleaned the structure first), `elapsed:` **5–10 minutes** (ESM-IF samples residue by
residue; about 6–12 s per design on 4 CPU cores).

**Check the result: did only the region change?** The designs come back as FASTA; compare each to the wild type.

```bash
protops run result $GEN --out data/petase/designs.fasta
python3 -I - <<'PY'
def fasta(path):
    return [''.join(block.split('\n')[1:]) for block in open(path).read().split('>')[1:]]
wild_type = fasta('data/petase/controls.fasta')[0]
region = {117,119,121,140,159,165,168,180,186,188,214,224,233,280}
designs = fasta('data/petase/designs.fasta')
changed = [[i + 30 for i, (a, b) in enumerate(zip(wild_type, d)) if a != b] for d in designs]
print(len(designs), 'designs; all changes inside the region:', all(set(c) <= region for c in changed))
print('changed positions per design: min', min(map(len, changed)), 'max', max(map(len, changed)))
PY
```

*You should see* `50 designs; all changes inside the region: True` and `min 9 max 12`: ESM-IF changed 9–12 of the
14 free positions in each design, and none of the other 249. A typical design relative to the wild type:
`L117T Q119D S121D T140G I168V D186W S214G R224S N233R R280T`.

## Step 7 · Score with ESM-2

Now judge the 50 designs, and the 25 controls for comparison, with a different model. ESM-2 is a protein language
model; it never sees the structure. For each sequence it gives `esm2_ll`, the average log-probability it assigns to
the residues (closer to 0 = "looks more like a natural protein"), and `esm2_perplexity`, which is `exp(-ll)`.
The `esm2` wrapper now uses the 650M checkpoint, with `mode=regular` (one unmasked pass, as here) or `mode=masked`. The numbers and plots
below were recorded with the 8M model, so they are not comparable with a fresh run.

```bash
S2=$(protops run submit --model esm2 --task score --sequences $GEN \
       --start-runner | awk '/^RUN-/ {print $1}')
S2C=$(protops run submit --model esm2 --task score --sequences data/petase/controls.fasta \
       --start-runner | awk '/^RUN-/ {print $1}')
protops run wait $S2; protops run wait $S2C
protops run result $S2 --format csv --out data/petase/designs_esm2.csv
protops run result $S2C --format csv --out data/petase/controls_esm2.csv
head -c 400 data/petase/controls_esm2.csv; echo
```

*You should see* two `succeeded` lines (`50 produced`, `25 produced`; about a minute each, mostly the container
starting) and a CSV with one row per sequence: `id,parents,sequence,structure,esm2_ll,esm2_perplexity`. Note `--sequences
$GEN`: a run's output feeds the next run directly.

## Step 8 · All scores in one CSV

ESM-2 judged the sequence without the structure. ESM-IF can also *score*: given a sequence and the backbone it asks
how well the sequence fits (`esm_if_ll`, higher is better). It is slow on a CPU (≈ 10 s per sequence), so this is the
longest wait of the quick-start; with thousands of designs score only the best few dozen (the CSV may leave the
column empty). Then **one script** joins everything into **one CSV**.

```bash
IFD=$(protops run submit --model esm-if --task score --sequences $GEN \
        --structures $STR --param chain=A --start-runner | awk '/^RUN-/ {print $1}')
IFC=$(protops run submit --model esm-if --task score --sequences data/petase/controls.fasta \
        --structures $STR --param chain=A --start-runner | awk '/^RUN-/ {print $1}')
protops run wait $IFD; protops run wait $IFC
protops run result $IFD --format csv --out data/petase/designs_esm_if.csv
protops run result $IFC --format csv --out data/petase/controls_esm_if.csv
python3 -I research/petase/scores_csv.py --controls-fasta data/petase/controls.fasta --out data/petase/scores.csv \
  data/petase/designs_esm2.csv data/petase/controls_esm2.csv data/petase/designs_esm_if.csv data/petase/controls_esm_if.csv
```

*You should see* `data/petase/scores.csv: N unique sequences` (the unique designs plus the 25 controls). The CSV has a
row per unique sequence: `name` and `group` (design, wild type, stabilized, less-stable variant, destabilizing
single), `esm2_ll`, `esm2_perplexity`, `esm_if_ll`, `esm_if_perplexity`, `n_subs` and `substitutions` (vs the wild
type, in the structure's numbers).

The outputs of this run are committed in `data/petase/` (75 unique sequences), so you can compare yours against them.

## Step 9 · Everything else: one notebook

Ranking, plots, how to read the result and what not to conclude, and the notes on going to 5,000 designs all live in
**one notebook** that reads only `scores.csv`.

```bash
pipenv run pip install pandas matplotlib jupyterlab      # once; Pipfile untouched
python3 -I research/petase/make_notebook.py              # writes data/petase/eda_and_analysis.ipynb
pipenv run jupyter lab data/petase/eda_and_analysis.ipynb
```

It has the control and top-design ranking tables, six plots (`esm2_ll` histogram with the controls as coloured
lines, each control minus the wild type, substitutions against score, a heatmap of what ESM-IF chose at the 14
positions, how many designs carry each literature substitution, `esm2_ll` against `esm_if_ll`) and the caveats.
The executed notebook (with its outputs) is committed as `data/petase/eda_and_analysis.ipynb`; regenerating it overwrites it.

To try your own protein: import its structure, make a controls FASTA (include variants the paper reports as worse),
set `REGION` from *its* papers, and **check the wild-type letter at every position first**
(`research/petase/make_controls.py` is the template).

## Step 10 · Clean up

```bash
docker rm -f $(docker ps -aq --filter label=protops.run=$GEN) 2>/dev/null     # leftover runner/model containers of step 6
docker compose down -v                                                       # stops the example, deletes its database
rm -f "$PROTOPS_ENV_FILE"                                                    # this example's login
```

---

## Files and tests

| File | What |
|---|---|
| `research/petase/make_controls.py` | wild type + 3 stabilized + 21 reported-less-stable variants from the structure, with the numbering check |
| `research/petase/scores_csv.py` | joins every score CSV into one `scores.csv` (step 8) |
| `research/petase/make_notebook.py` | writes `eda_and_analysis.ipynb`: ranking, plots, how to read it (step 9) |
| `models/esm_if/adapter.py` | the `design_positions` parameter ([ESM-IF README](../../models/esm_if/README.md)) |
| `tests/examples/test_petase.py`, `tests/models/test_esm_if.py` | their tests: `pipenv run pytest -q tests/examples tests/models/test_esm_if.py` |
