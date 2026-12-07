# Example: fold ubiquitin with AlphaFold2, by hand

*Created 2026-11-02.* Give **AlphaFold2** a protein *sequence* and it predicts the 3D structure. Here you fold **ubiquitin**
(76 residues) three times, with 1, 3 and 6 **recycles**, download each fold as a PDB, and look at them in a notebook against the
real crystal structure (1UBQ, shipped in this folder): how sure AlphaFold2 is (pLDDT, pTM), how far it is from the truth (RMSD),
where it is unsure, and what more recycles buy. You type every step yourself. CPU only, $0; about 10 minutes of waiting per fold
(most of it compiling the network), plus a one-off 11 GB image build.

```mermaid
flowchart LR
    %% INPUT
    Seq["🧬 ubiquitin sequence<br/>(76 aa, in the command)"]
    Crystal["📄 1ubq.pdb<br/>(crystal, shipped)"]

    %% APPLICATION
    subgraph Protops["protops (local, CPU)"]
        Fold["⚙️ generate = fold<br/>num_recycles 1 / 3 / 6"]
    end

    %% DATA
    Out[("📊 data/alphafold2/<br/>fold_r1,3,6 .csv + .pdb")]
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
protops build runner && protops build alphafold2           # the two images (first time: the model image is 11 GB, allow ≈ 20 min)
protops whoami                                             # check: it should say http://localhost:8000
```

`protops whoami` must show your **local** API: a terminal logged in to a cloud hub would rent that hub's machines.

## 1 · Fold the sequence

```bash
UBQ=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
protops run submit --model alphafold2 --task generate --sequences seq:$UBQ \
    --param model=4 --param num_recycles=1 --param seed=1 --start-runner                 # -> RUN-1
protops run wait RUN-1                                                                    # ≈ 5-10 min on a CPU
```

A fold is a `generate` task: the output is a structure stored against your sequence (no new sequence). `model=4` picks one of
AlphaFold2's five networks (the one Sumida et al. 2024 used for myoglobin); every parameter is explained in
[models/alphafold2/README.md](../../models/alphafold2/README.md). Watch the run at <http://localhost:8000/#/tables/public/runs>.

## 2 · Download the scores and the structure

```bash
mkdir -p data/alphafold2
protops run result RUN-1 --format csv --out data/alphafold2/fold_r1.csv        # alphafold2_plddt_mean and alphafold2_ptm
STR=$(tail -n 1 data/alphafold2/fold_r1.csv | cut -d, -f4)                       # the fold's handle, e.g. STR-1
protops structures export $STR --out data/alphafold2/fold_r1.pdb
```

`alphafold2_plddt_mean` is AlphaFold2's confidence, 0-100 (above 90 very high, below 50 do not trust); `alphafold2_ptm` is its
confidence in the whole fold, 0-1. The PDB carries the confidence of every residue in its B-factor column.

## 3 · More recycles

A **recycle** feeds the prediction back into the network to refine it. Fold again with 3 and 6 (`num_recycles` is the only
change); the notebook finds the files by the number in their names, `fold_r<N>`:

```bash
protops run submit --model alphafold2 --task generate --sequences seq:$UBQ \
    --param model=4 --param num_recycles=3 --param seed=1 --start-runner                 # -> RUN-2
protops run wait RUN-2 && protops run result RUN-2 --format csv --out data/alphafold2/fold_r3.csv
protops structures export $(tail -n 1 data/alphafold2/fold_r3.csv | cut -d, -f4) --out data/alphafold2/fold_r3.pdb
# the same three commands with num_recycles=6 (RUN-3, fold_r6.csv, fold_r6.pdb)
```

## 4 · Look at them: the notebook

```bash
python3 -I examples/alphafold2/make_notebook.py                      # writes data/alphafold2/folds_analysis.ipynb
pipenv run jupyter lab data/alphafold2/folds_analysis.ipynb          # jupyterlab is not in the Pipfile: once, `pipenv run pip install jupyterlab`
```

It shows, with plots:
1. **The scores and the real error**: mean pLDDT, pTM and the C-alpha RMSD to the crystal, side by side. A model can be sure and wrong.
2. **Where AlphaFold2 is unsure**: pLDDT per residue (dips are loops and ends) next to the real distance to the crystal per residue.
3. **The overlay**: the fold's C-alpha trace on the crystal's.
4. **Recycles**: pLDDT, pTM and RMSD against the number of recycles.

For reference, the wrapper's own check on the real model (`model=4`, 6 recycles) gave mean pLDDT 90.95 and **0.76 A RMSD** to the
crystal. The numbers from the 1 and 3 recycle runs are yours to read off the notebook; they are not recorded here.

## Test

```bash
PYTHONPATH=src pipenv run pytest -q tests/examples/test_alphafold2_example.py        # builds the notebook and runs its cells on fake folds; no Docker
```

**Unverified by me:** the full by-hand run above (the 11 GB image was not built here); the notebook and `structures export` are
tested, and the notebook's maths runs on the shipped crystal with shaken copies standing in for folds.
