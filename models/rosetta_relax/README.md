# rosetta-relax

> ## ⚠️ License: Rosetta / PyRosetta is free for academic and non-profit use ONLY
> **Commercial users need a proper Rosetta license** from the University of Washington
> ([RosettaCommons licensing](https://www.rosettacommons.org/), [PyRosetta licensing](https://www.pyrosetta.org/home/licensing-pyrosetta)).
> What that means here:
> - protops does not ship PyRosetta. **You build this image yourself** and accept the license while doing so
>   (`--build-arg ACCEPT_ROSETTA_LICENSE=yes`; the Dockerfile refuses to build without it).
> - **Never push the image to a public registry** (PyRosetta may not be redistributed). A private registry for your own use is fine.
> - The model logs this notice every time it loads, and the image carries it as a label (`org.protops.license-notice`).
> - `protops run reproduce --rebuild` stops at the license check on purpose (it cannot pass the build arg): build by hand once.
> - Overview of all model licences: [docs/model-licences.md](../../docs/model-licences.md).
>
> If you are not sure your use is covered, do not build this image.

Backbone and sidechain relaxation with Rosetta's **FastRelax** (PyRosetta): a **structure goes in, a relaxed structure comes
out**, with Rosetta's energy and the CA RMSD to the input. FastRelax repeats sidechain repacking and minimization of the
sidechains and the backbone while ramping the repulsive term of the score function, which removes clashes and strain from a
designed or predicted model. Reference: Conway et al. 2014, *Relaxation of backbone bond geometry improves protein energy
landscape modeling*, Protein Sci; score function: Alford et al. 2017, *The Rosetta all-atom energy function*, JCTC.

```
 PDB --> [bleaching: protein chains, first altloc, no water, no ligands] --> FastRelax (ref2015) --> relaxed PDB
                                                                                                  + rosetta_relax_total_score  (REU)
                                                                                                  + rosetta_relax_rmsd_to_input (CA, A)
```

## When to use it

| You want to | Use |
|---|---|
| clean up a **predicted or designed** model (AlphaFold2, ESMFold, RFdiffusion + ProteinMPNN) without it drifting | the defaults (`constrain_to_start=true`) |
| find the **nearest energy minimum**, allowing the backbone to move freely | `--param constrain_to_start=false` |
| an **ensemble** of relaxed models, then pick the lowest energy | `--param nstruct=10`, sort the results by `rosetta_relax_total_score` |
| compare designs by energy | relax each with the **same** params, then compare `rosetta_relax_total_score` |
| a **quick look** (seconds) instead of a full relax | `--param max_iter=20` |

It is **not** a docking, design or loop-modelling tool, and it relaxes one structure at a time on **CPU** (no GPU needed or used).

## Task and output

| Task | Input items | Output |
|---|---|---|
| `generate` | a structure per item (`--structures`) | per input and per `nstruct`: the relaxed PDB, `rosetta_relax_total_score`, `rosetta_relax_rmsd_to_input`. **No new sequence** (the sequence does not change) |

The output keeps the input's `item_id` and has no `parent_id`: protops stores the relaxed structure in the structure catalog
(`STR-n`) of the run and creates no sequence row. There is no `score` task.

## Parameters (`--param KEY=VALUE`)

| Param | Default | Values | What it does |
|---|---|---|---|
| `constrain_to_start` | `true` | `true` / `false` | **Constrained relax**: holds the backbone near the input with coordinate restraints, so the model is cleaned up, not remodelled. `false` = **free relax**: the backbone may move to the nearest minimum. The restraints are removed before the final scoring, so the energy is comparable between the two modes |
| `nstruct` | `1` | integer >= 1 | Number of relaxed models **per input**. Each is its own output with its own score (model *i* uses `seed + i`). It does **not** pick the best one: sort by `rosetta_relax_total_score` yourself |
| `max_iter` | `200` | integer >= 1 | Minimizer iterations per minimization round. Lower is faster and less relaxed (on 1CRN: `20` gives -92.7 REU, `200` -96.8 REU); `200` is the usual setting |
| `scorefxn` | `ref2015` | `ref2015`, `ref2015_cart` | The Rosetta score function. `ref2015` is the standard all-atom function; `ref2015_cart` adds Cartesian-space bond terms. **Energies of different score functions are not comparable.** Others (`talaris2014`, `beta_nov16`, ...) need extra PyRosetta init flags and are rejected with a message |
| `seed` | `0` | integer | Random seed (model *i* uses `seed + i`). The same input, params and seed give the same result |

A wrong value (`nstruct=0`, an unknown `scorefxn`) fails the run **up front**, before any structure is relaxed, with a message
naming the allowed values.

### Per-run bleaching (`--prep`)

Inputs are cleaned before they reach the model (recipe below). Change a step for one run with `--prep STEP.SETTING=VALUE`;
`protops run prep` shows the recipe.

```bash
protops run submit --model rosetta-relax --task generate --structures complex.pdb --prep keep_chains.chains=A   # relax chain A only
```

## Inputs, results and errors

- **Input:** a PDB with a protein. Water, ligands and ions are removed by the recipe (Rosetta has no `ref2015` parameters for
  most ligands, so keeping them with `drop_hetatm.keep=...` usually fails: unverified here), and only the first alternative
  location of an atom is kept. Multi-chain structures: all protein chains are kept and relaxed together (not run on a complex here: unverified).
- **An item without a structure** (a sequence only) comes back with `status="error"` ("needs a structure"); the run carries on.
- **A structure PyRosetta cannot read** comes back with `status="error"` and PyRosetta's message; the run carries on.
- **Scores:** `rosetta_relax_total_score` is in Rosetta Energy Units (REU), **lower is better**; it scales with chain length, so
  compare only structures of the same protein. `rosetta_relax_rmsd_to_input` is the CA RMSD to the input in
  angstrom: on 1CRN a constrained relax moved the CA atoms 0.35 A, a free one 0.66 A (one protein only: expect other numbers).

## Build and run

```bash
# 1. build: you accept the Rosetta license here (academic / non-profit use only; commercial users need a Rosetta license)
DOCKER_BUILD_ARGS="--build-arg ACCEPT_ROSETTA_LICENSE=yes" protops build rosetta_relax          # the installer downloads PyRosetta (1.7 GB)
# the mirror is slow and drops long connections? fetch the wheel once (resumable), then build from the local file:
models/rosetta_relax/fetch_wheel.sh .wheel                  # checks the size and the sha256 of the file
DOCKER_BUILD_ARGS="--build-arg ACCEPT_ROSETTA_LICENSE=yes --build-context pyrosetta=.wheel" protops build rosetta_relax

# 2. check it
scripts/smoke_model.sh rosetta_relax                         # /health, /metadata, /run, /results
protops models inspect protops-model-rosetta-relax:latest    # its tasks and bleaching recipe

# 3. run it
protops run submit --model rosetta-relax --task generate --structures my.pdb                                  # defaults
protops run submit --model rosetta-relax --task generate --structures my.pdb --param constrain_to_start=false  # free relax
protops run submit --model rosetta-relax --task generate --structures my.pdb --param nstruct=10               # 10 models
```

A hands-on walk-through on ubiquitin, with a before/after notebook: [examples/rosetta_relax](../../examples/rosetta_relax/README.md).

## Running example (verified on the real image, 2026-11-23)

Relax crambin (1CRN, 46 residues) through the whole stack: local hub, runner, model container, results in the DB.

```bash
scripts/up.sh                                                   # hub on :8000 (Postgres + API)
protops login --url http://localhost:8000
DOCKER_BUILD_ARGS="--build-arg ACCEPT_ROSETTA_LICENSE=yes --build-context pyrosetta=.wheel" protops build rosetta_relax
protops run submit --model rosetta-relax --task generate --structures tests/protops_catalog/fixtures/pdb_1CRN.pdb --start-runner
protops run status RUN-1                                        # succeeded, 1 produced
protops run result RUN-1 --format csv                           # id (STR-n), rosetta_relax_total_score, rosetta_relax_rmsd_to_input
curl localhost:8000/api/v1/structures/STR-2 > relaxed.pdb       # the relaxed structure
```

### Measured on the real image (1CRN, 46 residues, this laptop's CPU, 2026-11-23)

| Run | `rosetta_relax_total_score` | `rosetta_relax_rmsd_to_input` | Note |
|---|---|---|---|
| defaults (constrained, `max_iter=200`) | -96.8 REU | 0.35 A | `protops run submit` end to end: 25 s, result stored as `STR-n` |
| `constrain_to_start=false` (free) | -98.8 REU | 0.66 A | lower energy, the backbone moved further: the point of the switch |
| `max_iter=20` | -92.7 REU | 0.24 A | quick look: less relaxed, higher energy |
| `nstruct=3` (seeds 0, 1, 2) | -96.78 / -96.77 / -96.70 REU | 0.35 / 0.35 / 0.39 A | three outputs; model 0 equals the single run, model 1 equals `seed=1` |
| `scorefxn=ref2015_cart` | -43.2 REU | 0.37 A | a different score function: the energy is **not** comparable with `ref2015` |
| `--param constrain_to_start=false --param nstruct=2` | -98.8 / -97.5 REU | 0.66 / 0.44 A | through `protops run submit`: 24 s, two catalog structures |

| Image | Value |
|---|---|
| size | 5.31 GB (`docker images`; the PyRosetta wheel is 1.67 GB) |
| model load | about 8 s until `/health` answers |
| time per structure | 15-45 s for a 46-residue protein on CPU; grows with chain length (not measured beyond 1CRN) |
| same `seed`, run twice | identical score and structure |

Errors, seen on the same image: `scorefxn=talaris2014` fails the run up front with `scorefxn must be one of ref2015, ref2015_cart, got
'talaris2014'`; a sequence-only item and a garbage structure each come back as one `status="error"` item and the others still relax.


## How it works and limits

- **A worker process.** PyRosetta runs in its own process (`adapter.py`): its state is per thread (init on one thread, relax on
  another segfaults) and `FastRelax` holds the Python GIL, which froze `/health`, `/results` and cancel for the whole relax when it
  ran inside the server. In the worker, init and every relax share one main thread and the server stays live.
- **The constraint switch.** `constrain_to_start` sets Rosetta's global option `relax:constrain_relax_to_start_coords` before each
  relax: the `FastRelax` setter of the same name changes nothing in this PyRosetta build.
- **CPU only**, one structure at a time (one worker); the image is large (PyRosetta wheel 1.67 GB).
- **Cancel** is expected to take effect between structures, not in the middle of a relax (not tested).
- **A crash in Rosetta** (a segfault on one structure) kills the worker process only: that item comes back with `status="error"`
  ("the PyRosetta worker crashed") and a new worker starts for the next items (test with a worker that exits; not seen on the real
  image, where no structure has crashed it).
- Scores of different `scorefxn` values, or of structures of different proteins, are not comparable.

## License, again

Rosetta / PyRosetta: **academic and non-profit use only; commercial users need a Rosetta license** (see the top of this page and
[docs/model-licences.md](../../docs/model-licences.md)). protops itself is MIT; this folder only contains the wrapper, not PyRosetta.

## Bleaching recipe

What protops does to every input before sending it to this model (see
[bleaching](../../docs/deep-dives/bleaching.md)). Generated from `INFO` in `main.py`
(`PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc`); don't edit by hand.

<!-- recipe:start -->
| # | Step | Works on | Settings | What it does |
|---|---|---|---|---|
| 1 | `keep_chains` | structure | `chains='protein'` | Keep the protein chains (`chains="protein"`), or only the chains named (`chains="A,B"`). |
| 2 | `first_altloc` | structure | defaults | Where an atom has alternative positions, keep only the first one. |
| 3 | `drop_water` | structure | defaults | Remove water molecules (HOH). |
| 4 | `drop_hetatm` | structure | defaults | Remove ligands and ions (HETATM groups other than water), except the residue names in `keep` (e.g. HEM). |
<!-- recipe:end -->

## Tests

```bash
pipenv run pytest -q tests/models/test_rosetta_relax.py    # task methods with a fake model: no weights, no Docker
```
