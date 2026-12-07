# models/: one folder per model image

Every model protops can run is a folder here, and each folder is a complete
Docker build context, built **from the repo root** so its Dockerfile can copy
the shared harness from `src/`. Nothing is packaged: an image's harness version is the
git commit it was built from.

```
models/<name>/
  adapter.py   # the model: load() + one @task method per task it does; see src/protops_model_harness/adapter.py
  main.py      # INFO = ModelInfo(name, version, prep=[...]); serve(Adapter(), INFO) under __main__
  Dockerfile   # FROM a base, COPY the harness + this folder, CMD python -m <name>.main
  README.md    # what it does, its tasks, and its generated bleaching recipe
```

## Quickstart

```bash
protops build mock_model                    # -> protops-model-mock-model:<git sha> + :latest
# the image is labelled with the commit it was built from, so a run can record it and `protops run reproduce RUN-n --rebuild` can build it again (commit first: a dirty tree is labelled dirty and can't be rebuilt)
scripts/smoke_model.sh mock_model 8790 generate      # run it and walk /health, /metadata, /run, /results (one task)
```

## Models

| Folder | Task | Output | Params |
|---|---|---|---|
| [`mock_model`](mock_model/README.md) | `score`, `generate` | score: `length` + `hydrophobic_fraction` per input. generate: point mutants, linked to the input by `parent_id`; an empty input yields a `status="error"` item. One model, two tasks, like ESM-IF | `num_per_input` (2), `seed` (0), `delay_s` |
| [`esm_if`](esm_if/README.md) | `generate`, `score` | designed sequences for a backbone; `esm_if_ll` + `esm_if_perplexity` for a (sequence, backbone) pair. The first real model; `FROM protops-hf-base` (`protops build esm_if` builds it first if the machine has none) | `num_samples`, `temperature`, `chain`, `seed`, `design_positions` |
| [`esm2`](esm2/README.md) | `score` | `esm2_ll` + `esm2_perplexity` (regular, default), `esm2_pll` + `esm2_pll_perplexity` (`mode=masked`) or `esm2_mm` against a `wildtype` (ESM-2 650M, no structure needed). Written with `/create-model-wrapper` | none |
| [`proteinmpnn`](proteinmpnn/README.md) | `generate`, `score` | designed sequences for a backbone (with `proteinmpnn_ll`); `proteinmpnn_ll` + `proteinmpnn_ll_total` for a (sequence, backbone) pair. The recipe of Sumida et al. 2024 is three params: `fixed_positions`, `omit_aas`, `temperature` (+ `noise=20`). `FROM protops-hf-base` | `num_samples`, `temperature`, `seed`, `chain`, `fixed_positions`, `omit_aas`, `noise`, `weights` |
| [`alphafold2`](alphafold2/README.md) | `generate` | one PDB per sequence (stored against the input sequence, no new sequence), with `alphafold2_plddt_mean` + `alphafold2_ptm`. AlphaFold2 via ColabFold 1.6.1, single-sequence mode, 11.4 GB image (CPU works, slowly). Own base: python + jax | `model`, `num_recycles`, `seed` |
| [`rfdiffusion`](rfdiffusion/README.md) | `generate` | backbone-only PDBs (poly-Gly placeholder sequence, no scores): unconditional (length from the input sequence), partial diffusion, motif scaffolding, binder design. `symmetric` / `fold_conditioned` raise (future versions). GPU only; own base (python + torch 1.12 + DGL) | `mode`, `contigs`, `num_samples`, `hotspot_res`, `partial_T`, `steps`, `deterministic` |
| [`openfold3`](openfold3/README.md) | `generate` | one PDB per sequence (stored against the input sequence, no new sequence), with `openfold3_plddt_mean` + `openfold3_ptm`. OpenFold3 0.5.1 (OpenBind-0 weights), no MSA unless `msa` is given, own Python 3.12 base. 14.7 GB image. Wants a GPU (a CPU fold of 76 residues took 22-28 min) | `num_samples`, `seed`, `low_mem`, `msa` |
| [`esmfold`](esmfold/README.md) | `generate` | one PDB per sequence (the structure is stored against the input sequence, no new sequence), with `esmfold_plddt_mean` + `esmfold_ptm`. `FROM protops-hf-base` | `num_recycles`, `chunk_size` |
| [`proteina`](proteina/README.md) | `generate` | new C-alpha-only backbones (PDB, poly-Ala, `parent_id` = the input), in five modes: `unconditional`, `fold_class` (CATH code), `motif_scaffolding` (adds `proteina_motif_rmsd`), `autoguidance`, `long_chain` (300-800 residues). NVIDIA Proteina, baked weights, 25 GB image, NVIDIA non-commercial licence: keep it private. Wants a GPU | `mode`, `num_samples`, `seed`, `model`, `sampling`, `noise_scale`, `cath_code`, `guidance_weight`, `contigs`, `motif_min_length`, `motif_max_length`, `segment_order` |
| [`rosetta_relax`](rosetta_relax/README.md) | `generate` | backbone relaxation: a structure in, the FastRelax-relaxed PDB + `rosetta_relax_total_score` + `rosetta_relax_rmsd_to_input` out (no new sequence). **⚠️ Rosetta/PyRosetta is free only for academic and non-profit use; commercial users need a proper Rosetta license.** You build the image yourself with `--build-arg ACCEPT_ROSETTA_LICENSE=yes` and never push it to a public registry (see its README) | `constrain_to_start` (true), `nstruct` (1), `max_iter` (200), `scorefxn` (`ref2015` / `ref2015_cart`), `seed` (0) |

`delay_s` sleeps before each item, so a run lasts long enough to watch or cancel.

### Models to be implemented

No wrapper yet; not usable. Each becomes its own ticket when picked up, then moves into the table above.
We have ESMFold v1 (not ESMFold2) and RFdiffusion v1 (not 3); `FastRelax` is covered by `rosetta_relax`.

| | | | |
|---|---|---|---|
| Chai | ESMFold2 | ESM3 | ESMC |
| VESM | ImmuneBuilder | IntelliFold | Protenix |
| BioEmu2 | RFDiffusion 3 | BindCraft | BindCraft2 |
| BoltzGen | LigandMPNN | SolubleMPNN | ThermoMPNN |
| PerPatch | ProteinSol | DSSP | chi1 |
| SimpleDesign | BoltzProt-1 | | |

## Adding a model

Use the `/create-model-wrapper` skill (`.claude/skills/create-model-wrapper/SKILL.md`). Point it at a
Hugging Face id, a git repo, or a Docker image. It scaffolds the folder, writes the model-specific code,
then builds and smoke-tests the image. `models/esm2/` was made this way.

**Nothing to install:** the skill is committed here, so Claude Code finds it under `.claude/skills/`
in any clone of this repo. Skills are listed at session start, though — after checking out a branch
that adds or changes one, restart Claude Code before `/create-model-wrapper` shows up.

The scaffold alone (no Claude needed) writes the boilerplate, with `TODO(create-model-wrapper)`
wherever the model-specific code goes:

```bash
pipenv run python scripts/new_model.py esm2 --source facebook/esm2_t33_650M_UR50D \
  --source-type huggingface --task score          # + --task generate, --structures (backbone models)
grep -rn "TODO(create-model-wrapper)" models/esm2 tests/models/test_esm2.py   # what's left to write
```

The files it writes, and the rules each follows:

1. **`adapter.py`**
   - `load()` loads the weights once.
   - Each task the model does is a method marked `@task("generate")` / `@task("score")` that yields one `SequenceRecord` per result:
     - **score:** keep `item_id`, fill in `scores`.
     - **generate:** `item_id=None`, plus `parent_id`.
     - **one bad item:** `status="error"`.
   - The full rules are in `src/protops_model_harness/adapter.py`. An unwritten task method raises `NotImplementedError`, so the run fails loudly.
2. **`main.py`**
   - It declares the model's bleaching recipe: `INFO = ModelInfo(name=..., version=..., prep=[...])`. That's an ordered list of registered steps; `src/protops_prep/README.md` lists them.
   - `serve(...)` stays under `if __name__ == "__main__":`, so tools can read `INFO` without starting the server.
   - Refresh the README's recipe table after any change: `PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc`.
3. **`Dockerfile`**: one of the [container options](#container-options) below, by source type.
   - Hugging Face models use `FROM protops-hf-base` and bake their weights in.
   - The harness `COPY` lines are always last.
4. **`tests/models/test_<name>.py`**: a skip stub. Replace it with a couple of items through each task method, using a fake model. Then run `protops build <name> && scripts/smoke_model.sh <name>`.

### Container options

Where a model's own code comes from shapes its Dockerfile, never the adapter's interface, and it is
always **one container**. No option starts a second container per job: protops runs one container
per model, and has no networking between containers to add.

| Option | When | How the adapter reaches the model |
|---|---|---|
| **1** | A Hugging Face Hub model, or any importable Python API | `pip install` into the harness's environment, `FROM protops-hf-base` (pinned torch + transformers, no protops code); `load()` / the task methods call it in-process |
| **2** | A repo with its own inference code and no importable API (often CLI-only research code) | The Dockerfile installs the repo as-is, on *its* dependency stack; the adapter calls its CLI with `subprocess` and translates files to and from `SequenceRecord`s. No source edits |
| **3** | A repo whose dependencies conflict with the harness's | A second virtualenv inside the same container, called with `subprocess` as in Option 2. If the repo ships its own Docker image, `FROM` it and add the harness on top |

The weights are baked into the image at build time, never fetched at run time, so a run can be
repeated from the recorded image.

### A task the registry doesn't have yet

A model can only implement tasks registered in `src/protops_core/tasks.py` (`generate`, `score`, ...).
A new kind of task (e.g. `fold`, `embed`) is a registry entry there, plus a result writer if it produces
a new kind of output. That is platform work: give it its own ticket, then wrap the model.

### Why the recipe lives in the image

The bleaching recipe is part of `INFO` in `main.py`, so it is versioned with the image: the image
a run used tells you exactly how its inputs were cleaned. Changing a recipe means rebuilding the
image. (Not a recipe file per model in this repo, looked up by name: no image version would pin it,
and it would be kept in sync by hand.) See [bleaching](../docs/deep-dives/bleaching.md).

## Tests

```bash
pipenv run pytest tests/models -q    # adapters directly: no Docker, no HTTP
```
