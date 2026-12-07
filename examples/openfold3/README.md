# Example: fold ubiquitin with OpenFold3, by hand

*Created 2026-11-04.* Give **OpenFold3** (an open reproduction of AlphaFold3) a protein *sequence* and it predicts the 3D
structure. Here you fold **ubiquitin** (76 residues) with two random **seeds**, download each fold as a PDB, and look at them in a
notebook against the real crystal structure (1UBQ, shipped in this folder): how sure OpenFold3 is (pLDDT, pTM), how far it is from
the truth (RMSD), where it is unsure, and whether two seeds agree. You type every step yourself. No MSA, no network at run time.
To fold with a precomputed alignment (an MSA) instead, see [msa/](msa/run.sh).

**Cost and time.** On a CPU it works but is slow: **≈ 25-30 min per fold** (checked, 4 cores), plus a one-off 14.7 GB image build.
On the cloud hub's **T4 (16 GB)** a fold takes **≈ 1.5 min** of GPU (plus 4-6 min to start the VM; ≈ $0.05 per fold): see
[the same steps on the hub](#on-the-cloud-hub-gpu). $0 when you stay on your own machine.

```mermaid
flowchart LR
    %% INPUT
    Seq["🧬 ubiquitin sequence<br/>(76 aa, in the command)"]
    Crystal["📄 1ubq.pdb<br/>(crystal, shipped)"]

    %% APPLICATION
    subgraph Protops["protops (local)"]
        Fold["⚙️ generate = fold<br/>seed 0 / seed 1"]
    end

    %% DATA
    Out[("📊 data/openfold3/<br/>fold_s0,1 .csv + .pdb")]
    NB["📓 folds_analysis.ipynb<br/>pLDDT, RMSD, overlay"]

    %% FLOW
    Seq -->|1 · run submit| Fold
    Fold -->|2 · run result + structures export| Out --> NB
    Crystal --> NB

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef input fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Fold app
    class Out,NB data
    class Seq,Crystal input
```

## 0 · Start protops (once)

From the repo root, with Docker running and `bin/` on your `PATH` ([setup, section 0](../../docs/setup.md)):

```bash
protops up && protops login --url http://localhost:8000    # Postgres + API + web UI on this machine, and connect this terminal to it
protops build runner && protops build openfold3            # the two images (first time: the model image is 14.7 GB, allow ≈ 30 min)
protops whoami                                             # check: it should say http://localhost:8000
```

`protops whoami` must show your **local** API: a terminal logged in to a cloud hub would rent that hub's machines.

## 1 · Fold the sequence

```bash
UBQ=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
protops run submit --model openfold3 --task generate --sequences seq:$UBQ \
    --param seed=0 --start-runner                                                         # -> RUN-1
protops run wait RUN-1                                                                    # ≈ 25-30 min on a CPU
```

A fold is a `generate` task: the output is a structure stored against your sequence (no new sequence). The parameters
(`num_samples`, `seed`, `low_mem`) are explained in [models/openfold3/README.md](../../models/openfold3/README.md). Watch the run at
<http://localhost:8000/#/tables/public/runs>.

## 2 · Download the scores and the structure

```bash
mkdir -p data/openfold3
protops run result RUN-1 --format csv --out data/openfold3/fold_s0.csv         # openfold3_plddt_mean and openfold3_ptm
STR=$(tail -n 1 data/openfold3/fold_s0.csv | cut -d, -f4)                        # the fold's handle, e.g. STR-1
protops structures export $STR --out data/openfold3/fold_s0.pdb
```

`openfold3_plddt_mean` is OpenFold3's confidence, 0-100 (above 90 very high, below 50 do not trust); `openfold3_ptm` is its
confidence in the whole fold, 0-1. The PDB carries the confidence of every residue in its B-factor column.
For reference, the wrapper's own check (CPU, seed 0) gave **pLDDT 80.5, pTM 0.76 and 0.85 A RMSD** to the crystal.

## 3 · A second seed (optional, but it is what step 4 of the notebook compares)

The notebook finds the files by the number in their names, `fold_s<N>`:

```bash
UBQ=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG   # same sequence as step 1 (set it again if this is a new terminal)
protops run submit --model openfold3 --task generate --sequences seq:$UBQ --param seed=1 --start-runner   # -> RUN-2
protops run wait RUN-2 && protops run result RUN-2 --format csv --out data/openfold3/fold_s1.csv
protops structures export $(tail -n 1 data/openfold3/fold_s1.csv | cut -d, -f4) --out data/openfold3/fold_s1.pdb
```

## 4 · Look at them: the notebook

```bash
python3 -I examples/openfold3/make_notebook.py                      # writes data/openfold3/folds_analysis.ipynb
pipenv run jupyter lab data/openfold3/folds_analysis.ipynb          # jupyterlab is not in the Pipfile: once, `pipenv run pip install jupyterlab`
```

It shows, with plots:
1. **The scores and the real error**: mean pLDDT, pTM and the C-alpha RMSD to the crystal, side by side. A model can be sure and wrong.
2. **Where OpenFold3 is unsure**: pLDDT per residue (dips are loops and ends) next to the real distance to the crystal per residue.
3. **The overlay**: the fold's C-alpha trace on the crystal's.
4. **Do two seeds agree?** The RMSD between the two folds.

Compare with [examples/alphafold2](../alphafold2/README.md), which folds the same protein: same `generate` contract, same scores
(`*_plddt_mean`, `*_ptm`), so the same notebook idea applies.

## On the cloud hub (GPU)

Same example, but the fold runs on a GPU the hub rents for the run (setup: [docs/setup.md](../../docs/setup.md), cloud part).
Log in to the hub instead of step 0, ship the image once, and add `--gpu T4`:

```bash
protops login                                              # the hub's URL + key (`protops whoami` must show the hub, not localhost)
protops build openfold3 && protops images push openfold3   # once: the image (≈ 5.5 GB compressed) goes to the hub's registry
UBQ=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
protops run submit --model openfold3 --task generate --sequences seq:$UBQ --param seed=0 --gpu T4 --start-runner   # -> RUN-n
protops run wait RUN-n                                     # 4-6 min for the VM, then ≈ 1.5 min of folding
protops run result RUN-n --format csv                      # a row with a STR-n and the two scores: if it is empty, the fold failed
```

**Check it worked.** `run wait` printing `succeeded — 1 produced` is not enough: a model that failed on every item still reads
that way, and the only trace is a line in `protops run logs RUN-n` (this is how a missing C compiler in the image hid on a first
try, fixed in `models/openfold3/Dockerfile`). A good fold has a `STR-n` in the CSV.

**Getting the PDB.** `protops structures export STR-n` needs a hub whose API is new enough (it asks for
`/api/v1/structures/STR-n/file`); an older hub answers "the API has no /api/v1/structures/…/file". Until it is updated, read the file
from the hub's bucket (your AWS credentials; `protops whoami` prints the bucket as `storage:`):

```bash
aws s3 cp s3://<the bucket>/structures/STR-n.pdb data/openfold3/fold_s0.pdb
```

Then step 4 (the notebook) is unchanged.

**What the hub gave (2026-11-04, T4, seed 0):** RUN-56, 1 min 36 s, **pLDDT 81.2, pTM 0.77, 0.62 Å C-alpha RMSD** to the crystal
(the CPU check: 80.5, 0.76, 0.85 Å: same fold, different numeric path). Seed 1 (RUN-57): **pLDDT 72.6, pTM 0.67, 2.62 Å**, and
**2.49 Å** from seed 0: the two seeds disagree, and the lower confidence is the model saying so (step 4.4 of the notebook).
Stop nothing by hand: the VM is released when the run ends.

## Test

```bash
PYTHONPATH=src pipenv run pytest -q tests/examples/test_openfold3_example.py        # builds the notebook and runs its cells on fake folds; no Docker
```

**Verified on the hub (2026-11-04):** the steps of "On the cloud hub" with the T4 (RUN-56, seed 0), the PDB's RMSD to 1UBQ, and the
`structures export` error against an older hub. **Unverified by me:** the by-hand run on a CPU through a local `protops up`
(25-30 min a fold), and `structures export` against a hub whose API is current. The notebook's maths runs on the shipped crystal with
shaken copies standing in for folds.
