# Example: relax ubiquitin with Rosetta FastRelax, and compare it with the original

*Created 2026-11-24.* Give **rosetta_relax** a structure and it returns the same protein after Rosetta's **FastRelax**: sidechains
repacked, the energy minimized, hydrogens added. Here you relax the crystal structure of **ubiquitin** (1UBQ, 76 residues, shipped
in `examples/alphafold2/`) and look at the original and the relaxed copy side by side in a notebook: how much the atoms moved
and where, whether the backbone angles changed, and what the Rosetta energy gained. CPU only, $0; about 35 s for the relax.

> ⚠️ **License:** Rosetta/PyRosetta is free for academic and non-profit use only; commercial users need a Rosetta license.
> You build the image yourself and accept that at build time ([models/rosetta_relax/README.md](../../models/rosetta_relax/README.md)).
> Never push the image to a public registry.

```mermaid
flowchart LR
    %% INPUT
    Crystal["📄 1ubq.pdb<br/>(original, shipped)"]

    %% APPLICATION
    subgraph Protops["protops (local, CPU)"]
        Relax["⚙️ generate = FastRelax<br/>ref2015, backbone held near the start"]
        Score["⚙️ score_input.py<br/>ref2015 on the original, in the same image"]
    end

    %% DATA
    Out[("📊 data/rosetta_relax/<br/>scores.csv, relaxed.pdb,<br/>original_score.json")]
    NB["📓 relax_analysis.ipynb<br/>energy, RMSD, Ramachandran, overlay"]

    %% FLOW
    Crystal -->|1 · run submit| Relax -->|2 · run result + download| Out
    Crystal -->|3 · docker run| Score --> Out
    Out --> NB
    Crystal --> NB

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef input fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Relax,Score app
    class Out,NB data
    class Crystal input
```

## The one-liner

From the repo root, with Docker running and `bin/` on your `PATH` ([setup, section 0](../../docs/setup.md)):

```bash
ACCEPT_ROSETTA_LICENSE=yes models/rosetta_relax/example.sh --structure examples/alphafold2/1ubq.pdb --out data/rosetta_relax
```

It builds the image if missing (needs the PyRosetta wheel: `models/rosetta_relax/fetch_wheel.sh .wheel`), starts its **own** stack
(project `protops-example`, your `protops login` is untouched, port 8000 must be free), relaxes, writes `scores.csv` and
`relaxed.pdb` into `data/rosetta_relax/`, and stops the stack. Then do step 3 and 4 below. Or do it all by hand:

## 1 · Start protops and relax

```bash
protops up && protops login --url http://localhost:8000          # Postgres + API on this machine; connect this terminal to it
DOCKER_BUILD_ARGS="--build-arg ACCEPT_ROSETTA_LICENSE=yes --build-context pyrosetta=.wheel" protops build rosetta_relax   # + protops build runner
protops whoami                                                    # must say http://localhost:8000
protops run submit --model rosetta-relax --task generate --structures examples/alphafold2/1ubq.pdb --start-runner   # -> RUN-1
protops run wait RUN-1
```

## 2 · Download the relaxed structure and its scores

```bash
mkdir -p data/rosetta_relax
protops run result RUN-1 --format csv --out data/rosetta_relax/scores.csv      # rosetta_relax_total_score, rosetta_relax_rmsd_to_input
protops structures export $(tail -n 1 data/rosetta_relax/scores.csv | cut -d, -f4) --out data/rosetta_relax/relaxed.pdb
```

## 3 · Score the original the same way

The model reports the energy of the **relaxed** structure only. For a before/after comparison the original needs the same score
function, so `score_input.py` runs it inside the same image (no relaxing; protein atoms only, like the run's cleaning recipe):

```bash
docker run --rm -v "$PWD/examples:/x:ro" protops-model-rosetta-relax:latest python /x/rosetta_relax/score_input.py /x/alphafold2/1ubq.pdb \
    2>/dev/null | tail -n 1 > data/rosetta_relax/original_score.json         # {"scorefxn": "ref2015", "total_score": ..., "residues": 76}
```

## 4 · Look at them: the notebook

```bash
python3 -I examples/rosetta_relax/make_notebook.py                   # writes data/rosetta_relax/relax_analysis.ipynb
pipenv run jupyter lab data/rosetta_relax/relax_analysis.ipynb       # jupyterlab is not in the Pipfile: once, `pipenv run pip install jupyterlab`
```

1. **The numbers:** energy before and after, C-alpha and all-heavy-atom RMSD, and the model's own RMSD as a cross-check.
2. **Where it moved:** per-residue C-alpha shift (backbone) and farthest sidechain-atom shift.
3. **Backbone angles:** a Ramachandran map with an arrow from each original (phi, psi) to its relaxed value.
4. **Overlay:** the two C-alpha traces superposed.

## What you should see (measured, 2026-11-24, defaults: constrained, `max_iter=200`, `seed=0`)

| | Value |
|---|---|
| Rosetta energy, original (crystal, not relaxed) | +32.7 REU |
| Rosetta energy, relaxed | -255.4 REU (**-288 REU**) |
| C-alpha RMSD, original vs relaxed | 0.87 A (the model reports 0.87 A) |
| all heavy atoms RMSD | 1.31 A |
| median change of a backbone angle | 5 degrees (largest 43) |
| most moved | the last residues of the C-terminal tail (the last C-alpha moves 5.2 A) and surface sidechains (up to 5.7 A) |
| run time | about 35 s on this laptop's CPU (running to `succeeded`; the runner start adds ~20 s) |

Energies are only comparable on the same protein with the same score function. Add `--param constrain_to_start=false` to the one-liner (or to
`run submit`) to let the backbone drift for a lower energy.

## Test

```bash
PYTHONPATH=src pipenv run pytest -q tests/examples/test_rosetta_relax_example.py     # builds the notebook, runs its cells on a fake relaxed copy; no Docker
```

**Unverified by me:** the by-hand steps 1-2 (I ran the one-liner, which does the same through the same CLI, on an isolated stack,
and ran step 3 and the notebook's cells on its output); opening the notebook in Jupyter itself (its cells were executed headless).
