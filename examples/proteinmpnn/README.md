# Example: design sequences with ProteinMPNN, by hand

*Created 2026-11-02.* Take a protein backbone, ask **ProteinMPNN** for new sequences that should fold into it (keeping the
start of the protein fixed and banning cysteine, the recipe of Sumida et al. 2024), download them as a CSV and look
at them in a notebook: the **multiple alignment** and **how similar** the sequences are. You type every step yourself.
Crambin (1CRN, 46 residues) ships with the repo, so there is nothing to download. CPU only, $0, about 20 minutes.

```mermaid
flowchart LR
    %% INPUT
    PDB["📄 1CRN backbone<br/>(shipped in the repo)"]

    %% APPLICATION
    subgraph Protops["protops (local, CPU)"]
        Gen["⚙️ generate<br/>8 designs, positions 1-10 fixed, no C"]
    end

    %% DATA
    CSV[("📊 data/proteinmpnn/designs.csv")]
    NB["📓 designs_msa.ipynb<br/>alignment + similarity"]

    %% FLOW
    PDB -->|1 · structures import| Gen -->|2 · run submit| Gen
    Gen -->|3 · run result --format csv| CSV --> NB
    Gen -.->|4 · again at T = 0.3, 0.6, 1.0| CSV

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef input fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Gen app
    class CSV,NB data
    class PDB input
```

## 0 · Start protops (once)

From the repo root, with Docker running and `bin/` on your `PATH` ([setup, section 0](../../docs/setup.md)):

```bash
protops up && protops login --url http://localhost:8000    # Postgres + API + web UI on this machine, and connect this terminal to it
protops build runner && protops build proteinmpnn          # the two images (first time ≈ 5 min)
protops whoami                                             # check: it should say http://localhost:8000
```

`protops whoami` must show your **local** API: a terminal logged in to a cloud hub would rent that hub's machines.

## 1 · Import the structure

```bash
protops structures import src/protops_app/seed_data/1crn.pdb                          # -> STR-1
```

## 2 · Design the sequences

```bash
protops run submit --model proteinmpnn --task generate --structures STR-1 \
    --param num_samples=8 --param temperature=0.1 --param noise=20 --param seed=1 \
    --param fixed_positions=1-10 --param omit_aas=C --start-runner                     # -> RUN-1
protops run wait RUN-1                                                                  # a minute or two on a CPU
```

`fixed_positions=1-10` keeps crambin's residues 1-10 as they are, `omit_aas=C` bans cysteine elsewhere, and `temperature=0.1`
with `noise=20` is the setting the paper used. Every parameter is explained in
[models/proteinmpnn/README.md](../../models/proteinmpnn/README.md). Watch the run at <http://localhost:8000/#/tables/public/runs>.

## 3 · Download the designs as a CSV

```bash
mkdir -p data/proteinmpnn
protops run result RUN-1 --format csv --out data/proteinmpnn/designs.csv
```

One row per design: `sequence`, `parents` (the structure it was made for) and `proteinmpnn_ll`, the mean log-likelihood per
redesigned residue (higher = a better fit to the backbone; **not** a stability measure).

## 4 · Turn up the temperature

**Temperature** is how adventurous ProteinMPNN is: near 0 it nearly always takes its favourite residue, higher it samples more
freely. Run the same recipe at three more temperatures (`--param temperature=…` is the only change) and download each CSV with
the temperature in its name, `designs_t<T>.csv` (the notebook finds them by that name; step 3's `designs.csv` is T = 0.1):

```bash
protops run submit --model proteinmpnn --task generate --structures STR-1 \
    --param num_samples=8 --param temperature=0.3 --param noise=20 --param seed=1 \
    --param fixed_positions=1-10 --param omit_aas=C --start-runner                     # -> RUN-2
protops run wait RUN-2 && protops run result RUN-2 --format csv --out data/proteinmpnn/designs_t0.3.csv
# the same two lines with temperature=0.6 (RUN-3, designs_t0.6.csv) and temperature=1.0 (RUN-4, designs_t1.0.csv)
```

## 5 · Look at them: the notebook

```bash
python3 -I examples/proteinmpnn/make_notebook.py                     # writes data/proteinmpnn/designs_msa.ipynb
pipenv run pip install pandas matplotlib jupyterlab                  # once; the Pipfile is untouched
pipenv run jupyter lab data/proteinmpnn/designs_msa.ipynb
```

It shows, with plots:
1. **The alignment**: crambin on top and the designs below it, coloured by amino-acid class; a faded letter equals crambin's, so
   the changes stand out. (All designs share one backbone, so they have the same length and no gaps: no alignment program needed.)
2. **Agreement per position**: the share of designs that kept crambin's letter. The fixed part must be 100%.
3. **Similarity**: identity between every pair of sequences, and each design against crambin (about 50-60% is normal here;
   far below 30% would point at a wrong chain or numbering).
4. **The recipe check**: the fixed part kept in every design, zero cysteines in the redesigned part.
5. **Temperature**: higher temperature gives sequences less like crambin, less like each other and a worse fit to the backbone.
   A real run (8 designs each, seed 1):

   | temperature | % identical to crambin | % identical between designs | mean `proteinmpnn_ll` |
   |---|---|---|---|
   | 0.1 | 55 | 83 | -1.33 |
   | 0.3 | 51 | 66 | -1.48 |
   | 0.6 | 49 | 52 | -1.80 |
   | 1.0 | 42 | 39 | -2.32 |

## Test

```bash
PYTHONPATH=src pipenv run pytest -q tests/examples/test_proteinmpnn_example.py        # builds the notebook and runs its cells on a sample CSV; no Docker (skipped without pandas and matplotlib)
```
