# Example: design protein backbones with Proteina, all five modes

*Run 2026-11-17 on the cloud hub's T4.* **Proteina** (NVIDIA) draws brand-new protein **backbones** by flow matching. It writes
**C-alpha atoms only** (every residue `ALA`), so these are shapes, not designs with sequences. One task (`generate`), five modes:

| # | Mode | You give it | You get | Time on a T4 (incl. VM start) |
|---|---|---|---|---|
| 1 | `unconditional` | a sequence (only its **length**, 50-256, is used) | new backbones of that length | ≈ 10 min |
| 2 | `fold_class` | a sequence (its length) + `cath_code` | backbones of that CATH fold class | ≈ 9 min |
| 3 | `motif_scaffolding` | a structure + `contigs` (the residues to keep) | a scaffold around the kept residues, scored by `proteina_motif_rmsd` | ≈ 7 min |
| 4 | `autoguidance` | a sequence (its length, 50-256) | backbones from the 400M model, steered away from its early self | ≈ 15 min |
| 5 | `long_chain` | a sequence (its length, **300-800**) | long backbones from the long-chain model | ≈ 10 min |

4 designs per run; a run costs a few cents of T4 time (about 5-8 min of it is the VM starting). The seven cases below ≈ **75 min**.

```mermaid
flowchart LR
    %% INPUT
    Seq["🧬 100-residue sequence"]
    Ubq["📄 1ubq.pdb (ubiquitin)"]

    %% APPLICATION
    subgraph Protops["protops run submit --model proteina --task generate"]
        M1["1 unconditional"]
        M2["2 fold_class (cath_code)"]
        M3["3 motif_scaffolding (contigs)"]
    end

    %% DATA
    Out[("🗄️ backbones STR-n (PDB, CA only)")]
    Check["✅ check_backbones.py"]

    %% FLOW
    Seq --> M1 & M2
    Ubq --> M3
    M1 & M2 & M3 --> Out --> Check

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef input fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class M1,M2,M3 app
    class Out,Check data
    class Seq,Ubq input
```

> **Just want to see it all work?** `examples/proteina/test_modes.sh` runs the seven cases below, downloads the PDBs to `data/proteina/<case>/`
> and prints the checker's table (one case: `examples/proteina/test_modes.sh fold_beta`). The rest of this page is the same thing by hand.
> **No GPU?** The image also runs on a laptop CPU (a 60-residue 60M sample took a few minutes): `docker run -p 8791:8000 protops-model-proteina:latest`,
> then `POST /run` (see `scripts/smoke_model.sh`). Not a way to run a campaign.

## 0 · Connect to the hub and ship the image (once)

```bash
protops login                                                    # the hub's URL + key; `protops whoami` must show the hub
protops build proteina && protops images push proteina          # 25 GB (10.7 GB compressed): the checkpoints are baked in
```

The image holds NVIDIA's weights (non-commercial licence): keep the repository private. The hub needs a repository for the model; if the
push says it has none, create it as described in the setup notes (`protops up --aws` also does, but see the warning there about repos of models missing from your checkout).

## 1 · `unconditional`

```bash
G100=$(printf 'G%.0s' $(seq 1 100))                              # only the length (100) counts
protops run submit --model proteina --task generate --sequences seq:$G100 \
    --param mode=unconditional --param num_samples=4 --param seed=0 --gpu T4 --start-runner    # -> RUN-n
protops run wait RUN-n
```

**RUN-76:** four 100-residue backbones, neighbour CA distance 3.76-3.78 Å, no clash, size (Rg) 12.3-14.8 Å where a compact 100-mer is
12.7 Å. Three are one helix bundle (94-95 % helix); one is a strand-rich fold (54 % strand). Options: `model=60m` (the smaller model),
`sampling=ode` (deterministic path) and `noise_scale` (how noisy the stochastic path is).

## 2 · `fold_class`: ask for a CATH fold

`cath_code` is a CATH class at the Class (`1.x.x.x`), Architecture (`2.60.x.x`) or Topology (`3.40.50.x`) level. An unknown code is refused
with an error (upstream would silently read it as "no label").

```bash
protops run submit --model proteina --task generate --sequences seq:$G100 \
    --param mode=fold_class --param cath_code=2.x.x.x --param num_samples=4 --param seed=0 --gpu T4 --start-runner
```

Same command with `1.x.x.x` (mainly alpha), `2.x.x.x` (mainly beta) and `3.x.x.x` (alpha beta). **What came back** (mean of 4, 100 residues each):

| `cath_code` | run | helix | strand | Rg (Å) |
|---|---|---|---|---|
| `1.x.x.x` mainly alpha | RUN-77 | 92 % | 5 % | 13.6-16.2 |
| `2.x.x.x` mainly beta | RUN-78 | 30 % | 66 % | 12.4-13.1 |
| `3.x.x.x` alpha beta | RUN-79 | 39 % | 44 % | 12.1-13.7 |
| *(unconditional, for comparison)* | RUN-76 | 71 % | 15 % | 12.3-14.8 |

The class steers the secondary structure as it should. `guidance_weight` > 1 pushes harder towards the class (classifier-free guidance; not
explored here).

## 3 · `motif_scaffolding`: keep a piece, build the rest

`contigs` is the recipe: `15-25/A23-34/15-25` = "15 to 25 new residues, **keep residues 23-34 of chain A**, 15 to 25 new residues".
Ubiquitin's helix A23-34 is the motif (the same input as the RFdiffusion example). The scaffold's total length is asked for with
`motif_min_length`/`motif_max_length`.

```bash
protops run submit --model proteina --task generate --structures examples/alphafold2/1ubq.pdb \
    --param mode=motif_scaffolding --param contigs=15-25/A23-34/15-25 \
    --param motif_min_length=50 --param motif_max_length=70 --param num_samples=4 --gpu T4 --start-runner
protops run result RUN-n --format csv            # the proteina_motif_rmsd column
```

**RUN-81:** four scaffolds of 50-57 residues; the kept helix reappears with **`proteina_motif_rmsd` 0.13-0.17 Å** (all CA atoms of the
12 motif residues, after an optimal superposition). Around it: mostly one helix (78-98 %). One scaffold is stretched (Rg 14.0 Å for 52 residues,
a compact 52-mer is 9.9 Å): a motif RMSD says the motif is kept, not that the scaffold folds.

## Look at the results

In the web UI open the run (`#/runs/RUN-n`) and press **view 3D** on a structure: Proteina files are C-alpha-only, so the viewer draws the chain as a trace of spheres and sticks, not a cartoon.

```bash
python3 -I examples/proteina/check_backbones.py data/proteina/*/STR-*.pdb      # a table per file, --csv for a spreadsheet
protops structures get --run RUN-n --out my_structures/                        # PDBs of a run (needs the newer hub API)
```

`check_backbones.py` reads the C-alpha trace only: neighbour distance (3.80 Å is ideal), distance outliers (`breaks`: neighbours further than
4.2 Å or closer than 3.4 Å), `clashes`, size against `2.2·N^0.38`, and helix/strand shares estimated from CA distances. It is a sanity check,
not designability. On the hub 6-15 % of the neighbour steps fall outside 3.4-4.2 Å although the mean is right (3.76-3.82 Å): real Proteina
backbones are not ideal CA chains. Whether they fold is what section 4 checks.

## 4 · Are the backbones designable? Proteina → ProteinMPNN → ESMFold

Proteina draws a **C-alpha trace**; to design a sequence for it, ProteinMPNN needs N, C and O too. Its recipe has a `complete_backbone` step
that builds them from the CA trace (about 0.3 Å for N, 0.5 Å for C, 1.4 Å for O off the real atoms, measured on 5 held-out PDB entries), so you
just pass the Proteina structures on. A full backbone goes through that step untouched. Then fold the sequences and compare the fold with the
backbone (**scRMSD**: under 2 Å is the usual "designable" line):

```bash
protops run submit --model proteinmpnn --task generate --structures RUN-76 --param num_samples=8 --param seed=0 --gpu T4 --start-runner  # RUN-a
protops run wait RUN-a && protops run result RUN-a --format csv > designs.csv
protops run submit --model esmfold --task generate --sequences RUN-a --gpu T4 --start-runner                                           # RUN-b
protops run wait RUN-b && protops run result RUN-b --format csv > folds.csv
protops structures get --run RUN-b --out data/proteina/esmfold
python3 -I examples/proteina/self_consistency.py designs.csv folds.csv --designs data/proteina/unconditional --folds data/proteina/esmfold
```

**What came back** (the four designs of RUN-76, 8 ProteinMPNN sequences each, RUN-83 then RUN-84):

| design | sequences | best scRMSD | mean scRMSD | pLDDT of best | under 2 Å |
|---|---|---|---|---|---|
| STR-429 | 8 | 1.06 Å | 4.92 Å | 86.7 | 5/8 |
| STR-430 | 8 | 0.57 Å | 0.65 Å | 87.9 | 8/8 |
| STR-431 | 8 | 0.68 Å | 1.07 Å | 89.2 | 7/8 |
| STR-432 | 8 | 1.53 Å | 2.20 Å | 66.2 | 3/8 |

All four backbones are designable by that rule (best sequence under 2 Å), 23 of 32 sequences fold within 2 Å, and the best folds are confident
(pLDDT 87-89). The strand-rich design (STR-432) is the hardest. **The rebuilt atoms cost some accuracy**: on ubiquitin, ProteinMPNN
recovers 55 % of the native sequence from the real backbone and 29 % from a backbone rebuilt out of its CA trace alone (chance is about 6 %).
Four designs is a demo, not a benchmark.

## 5 · `autoguidance`: steer away from a weak copy of the model

The 400M model is sampled together with an early (10k steps) checkpoint of itself, and the sample is pushed away from what the weak copy
would draw (the ODE sampler, `guidance_weight` 2 by default). It is also available fold-conditioned: add `cath_code`.

```bash
protops run submit --model proteina --task generate --sequences seq:$G100 \
    --param mode=autoguidance --param num_samples=4 --param seed=0 --gpu T4 --start-runner       # add --param cath_code=3.x.x.x to condition
```

**RUN-85 (930 s incl. VM start and a 25 GB image pull):** four 100-residue backbones, neighbour distance 3.82-3.84 Å, **no outlier step and no clash**
(the plain `unconditional` runs above had 6-15 % outlier steps), 55-92 % helix. Two of the four are stretched (Rg 16.2 and 18.3 Å for a compact 12.7 Å).
Whether autoguidance designs fold better than plain ones was **not measured**.

## 6 · `long_chain`: 300-800 residues

```bash
L400=$(printf 'G%.0s' $(seq 1 400))
protops run submit --model proteina --task generate --sequences seq:$L400 \
    --param mode=long_chain --param num_samples=2 --param seed=0 --gpu T4 --start-runner       # one sample at a time by default (max_batch=1)
```

**RUN-86 (613 s):** two 400-residue backbones on a T4, no clash, size (Rg) 20.1 and 22.3 Å against 21.4 Å expected for a compact 400-mer, 79 % and 92 %
helix; 3 and 11 of 399 neighbour steps outside 3.4-4.2 Å. Memory grows with length squared: 800 residues were **not tried**; if a run reports
"out of GPU memory", lower the length (`max_batch` is already 1).

## Not covered

designing lengths outside 50-256 (`long_chain` covers 300-800; 257-299 is covered by neither), above 800 residues, and AlphaFold2 on the
output (only ESMFold was tried).
