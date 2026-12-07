# Example: design protein backbones with RFdiffusion, all four modes

*Updated 2026-11-16.* **RFdiffusion** draws brand-new protein *backbones* (the N, CA, C, O atoms, no side chains) by
diffusion, starting from noise. It has four modes, and this example runs each one by hand on the cloud hub's GPU:

| # | Mode | You give it | You get | Run time on a T4 |
|---|---|---|---|---|
| 1 | `unconditional` | a sequence (only its **length** is used) | brand-new backbones of that length | ≈ 6 min |
| 2 | `partial_diffusion` | a backbone | variants of it (noised a bit, then denoised) | ≈ 5 min |
| 3 | `motif_scaffolding` | a backbone + the residues to keep (`contigs`) | a scaffold built around the kept residues | ≈ 6 min |
| 4 | `binder` | a target backbone + `contigs` + `hotspot_res` | a new chain that should bind the target at the hotspots | ≈ 6 min |

Each run is **2 designs**; ≈ 4 min of each is the GPU VM starting, so a run costs about **$0.05**. All four ≈ **$0.25**.
Everything below was run on **2026-11-16** (RUN-71 to RUN-74) and the numbers are what came back.

```mermaid
flowchart LR
    %% INPUT
    Seq["🧬 100-residue sequence"]
    Ubq["📄 1ubq.pdb<br/>(ubiquitin, 76 aa)"]

    %% APPLICATION
    subgraph Protops["protops run submit --model rfdiffusion --task generate"]
        M1["1 unconditional"]
        M2["2 partial_diffusion"]
        M3["3 motif_scaffolding"]
        M4["4 binder"]
    end

    %% DATA
    Out[("🗄️ backbones<br/>STR-n (PDB)")]
    Check["✅ verify_mode.py<br/>+ pictures"]

    %% FLOW
    Seq --> M1
    Ubq --> M2 & M3 & M4
    M1 & M2 & M3 & M4 --> Out --> Check

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef input fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class M1,M2,M3,M4 app
    class Out,Check data
    class Seq,Ubq input
```

> **Just want to see it all work?** One command runs the four modes, checks the results and writes a report with pictures
> (≈ 25 min, ≈ $0.25): `examples/rfdiffusion/test_modes.sh` (one mode: `examples/rfdiffusion/test_modes.sh binder`).
> The rest of this page is the same thing typed by hand, so you can see what each step does.

## 0 · Connect to the hub and ship the image (once)

```bash
protops login                                                  # the hub's URL + key; `protops whoami` must show the hub
protops build rfdiffusion && protops images push rfdiffusion   # ≈ 9 GB: the first build downloads torch and DGL (≈ 20 min)
```

The hub needs an image repository for the model: if the push says it has none, run `protops up --aws` from this checkout.
RFdiffusion has no CPU mode, so every run below asks for a GPU (`--gpu T4`).

## 1 · `unconditional`: a new backbone from nothing

The run needs an input item, so the item is a **sequence of the length you want** (here 100 residues; its letters are ignored).

```bash
G100=$(printf 'G%.0s' $(seq 1 100))
protops run submit --model rfdiffusion --task generate --sequences seq:$G100 \
    --param mode=unconditional --param num_samples=2 --gpu T4 --start-runner          # -> RUN-n
protops run wait RUN-n                                                                # ≈ 6 min
```

![unconditional](images/unconditional.png)

**What came back (RUN-71):** two backbones of 100 residues, 3.77 Å between neighbours, no chain break, compactness (Rg)
12.9 and 14.9 Å where a folded 100-mer has about 12.7 Å. Both are helical bundles, the typical RFdiffusion design.

## 2 · `partial_diffusion`: variants of a backbone you have

Ubiquitin (`examples/alphafold2/1ubq.pdb`, 76 residues) goes in; `partial_T` says how far to noise it before denoising
(20 of the 50 steps; higher = further from the input).

```bash
protops run submit --model rfdiffusion --task generate --structures examples/alphafold2/1ubq.pdb \
    --param mode=partial_diffusion --param partial_T=20 --param num_samples=2 --gpu T4 --start-runner
protops run wait RUN-n
```

![partial_diffusion](images/partial_diffusion.png)

**What came back (RUN-72):** two 76-residue backbones that lie almost on top of the input (grey), **0.13 Å RMSD**. At
`partial_T=20` the designs are nearly copies; raise `partial_T` (e.g. 30-40) to get real variants (not tried yet).

## 3 · `motif_scaffolding`: keep a piece, build the rest

`contigs` is the recipe: `15-25/A23-34/15-25` = "15 to 25 new residues, then **keep residues 23-34 of chain A**, then 15 to 25 new
residues". Ubiquitin's helix A23-34 is the motif.

```bash
protops run submit --model rfdiffusion --task generate --structures examples/alphafold2/1ubq.pdb \
    --param mode=motif_scaffolding --param contigs=15-25/A23-34/15-25 --param num_samples=2 --gpu T4 --start-runner
protops run wait RUN-n
```

![motif_scaffolding](images/motif_scaffolding.png)

**What came back (RUN-73):** the motif is kept (red; it re-appears with **0.09 Å RMSD**) inside backbones of 48 and 52
residues. **But the scaffold is one long, nearly straight helix** (Rg ≈ 21 Å where a compact 50-mer has ≈ 10 Å): not a folded
domain. A longer contig, or a motif with more structure around it, may give RFdiffusion more to build on (not tried yet). This
is the kind of design a real campaign filters out.

## 4 · `binder`: a new chain that sticks to a target

The target is ubiquitin. `contigs=A1-76/0 40-60` = "keep the whole target (chain A, residues 1-76), start a new chain (`/0 `),
make it 40 to 60 residues". `hotspot_res` are the target residues the binder should touch (a hydrophobic patch here).
This mode uses the other checkpoint (Complex_base), already in the image.

```bash
protops run submit --model rfdiffusion --task generate --structures examples/alphafold2/1ubq.pdb \
    --param mode=binder --param 'contigs=A1-76/0 40-60' --param hotspot_res=A8,A44,A68 --param num_samples=2 --gpu T4 --start-runner
protops run wait RUN-n
```

![binder](images/binder.png)

**What came back (RUN-74):** the target is unchanged (grey, 0.1 Å) and each design has a new chain B of 50 and 56 residues
(blue). STR-427 lies along the hotspots (orange; closest atom **7.0 Å**); **STR-428 curves away from them (28.7 Å)**.
Both binders are single helices, so a real campaign would make many designs and keep the few that sit on the hotspots.

## 5 · Get the backbones and check them

`protops run wait` saying `succeeded` is not proof (a model that fails on every item reads the same); the files are.

```bash
protops run result RUN-n --format csv                  # one row per design; the `structure` column holds its STR-n on a current hub
mkdir -p data/rfdiffusion && protops structures export STR-n --out data/rfdiffusion/STR-n.pdb
```

A hub whose API is older than this branch leaves `structure` empty and cannot export; read the file from the hub's bucket
instead (`protops whoami` prints it as `storage:`; the designs are the newest STR-n after your run's input):

```bash
aws s3 cp s3://<the bucket>/structures/STR-n.pdb data/rfdiffusion/STR-n.pdb
```

Then check what you got, no model needed:

```bash
pipenv run python examples/rfdiffusion/check_backbones.py data/rfdiffusion/STR-*.pdb      # chain steps, breaks, compactness
pipenv run python examples/rfdiffusion/verify_mode.py motif_scaffolding data/rfdiffusion/STR-*.pdb --input examples/alphafold2/1ubq.pdb
```

`verify_mode.py` asks the question of each mode (right length? motif kept? target untouched, binder near the hotspots?).
Its answers for the runs above:

| Mode | Run | Result | Why |
|---|---|---|---|
| `unconditional` | RUN-71 | **PASS** | 100 residues, compact, no breaks |
| `partial_diffusion` | RUN-72 | **PASS** | same length, changed (0.13 Å), same fold |
| `motif_scaffolding` | RUN-73 | **FAIL** | motif kept, but the scaffold is stretched out (Rg ≈ 21 Å) |
| `binder` | RUN-74 | **FAIL** | one of two designs misses the hotspots (28.7 Å) |

A FAIL here means the *design* is poor for these settings (2 samples, one short motif), not that the wrapper is broken. Whether a
design would really fold or bind is not tested here: that is the next step.

## 6 · Next: sequences, then a fold check

A backbone has no amino acids yet (every residue is Gly). ProteinMPNN proposes sequences for it:

```bash
protops run submit --model proteinmpnn --task generate --structures RUN-n --param num_samples=4 --gpu T4 --start-runner
protops run wait RUN-m && protops run result RUN-m --format csv        # 4 sequences per backbone, with proteinmpnn_ll
```

Folding those back with `alphafold2` and keeping the sequences whose fold matches the backbone is the real test of a design:
see the [AlphaFold2 example](../alphafold2/README.md). **Unverified by me:** this step 6 (not run yet).

## Parameters and files

Every `--param` (`mode`, `contigs`, `num_samples`, `hotspot_res`, `partial_T`, `steps`, `deterministic`) is in
[models/rfdiffusion/README.md](../../models/rfdiffusion/README.md). Modes `symmetric` and `fold_conditioned` are future versions.

| File | What it is |
|---|---|
| [`test_modes.sh`](test_modes.sh) | steps 1-5 for all four modes in one go, then the report |
| [`verify_mode.py`](verify_mode.py) | the per-mode check |
| [`check_backbones.py`](check_backbones.py) | the generic chain check (steps, breaks, compactness) |
| [`render_structures.py`](render_structures.py) | draws the pictures above |
| [`make_report.py`](make_report.py) | writes `report.md` / `report.html` from the results |

```bash
PYTHONPATH=src pipenv run pytest -q tests/examples/test_rfdiffusion_example.py tests/examples/test_rfdiffusion_verify_mode.py tests/examples/test_rfdiffusion_report.py   # no Docker, no GPU
```
