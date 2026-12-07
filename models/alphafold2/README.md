# alphafold2

**AlphaFold2** ([Jumper et al., Nature 2021](https://www.nature.com/articles/s41586-021-03819-2)) run through
[ColabFold](https://github.com/sokrypton/ColabFold) v1.6.1 (MIT; the AlphaFold2 parameters are CC BY 4.0), `alphafold2_ptm`
weights baked into the image. It predicts a protein's 3D structure from its sequence. This image runs **single-sequence
mode only**: no alignment search, so no network and no sequence databases. That is the mode Sumida et al. 2024 used to filter
their myoglobin designs (pLDDT > 85, C-alpha RMSD < 1 A to the parent); their TEV filter used an alignment template, which
protops cannot pass yet, so that part is a documented deviation.

**Fold is a `generate` task.** The output keeps the input's `item_id` and carries the PDB, so the structure is stored
against the input sequence and **no second sequence row is created** (contract: `src/protops_model_harness/adapter.py`,
test: `tests/protops_service/test_page_writer.py`). A fold run therefore produces no sequences.

| Task | Input items | Output | Params |
|---|---|---|---|
| `generate` | sequences (a structure on the item is ignored) | one PDB per sequence, plus `alphafold2_plddt_mean` (mean pLDDT, 0-100, higher = more confident) and `alphafold2_ptm` (0-1) | `model` (1-5, which AlphaFold2 network; default 1; Sumida used 4 for myoglobin, 3 for TEV), `num_recycles` (default 3; Sumida used 10 and 6), `seed` (0) |

An item without a sequence, or one ColabFold produced nothing for, comes back as an item error and the run carries on.
Sequences are folded 16 at a time (the network compiles once per call, not per sequence).

**Checked on the real model** (CPU, image `protops-model-alphafold2` of 2026-10-25): ubiquitin (1UBQ, 76 residues,
`model=4`, `num_recycles=6`) gave `alphafold2_plddt_mean=90.95` and **0.76 A C-alpha RMSD to the crystal structure** (375 s).
Crambin (1CRN, 46 residues, `model=1`, `num_recycles=1`) gave pLDDT 39 and 10 A RMSD: a short protein with no alignment
and one recycle is a hard case for single-sequence AlphaFold2, and the low pLDDT said so. Read pLDDT before trusting a fold.

**Hardware.** The image is 11.4 GB (jax with CUDA libraries as wheels, plus 3.5 GB of parameters). It runs on a CPU, slowly
(about 5 min for 46-76 residues, mostly compiling the network); a real campaign needs a GPU host with the NVIDIA runtime
(unverified here: no GPU on the dev box). `scripts/smoke_model.sh alphafold2` stops waiting after 50 polls (about 75 s), which
is too short on a CPU: call the adapter directly in the container, as in the check above, or use a GPU.

```bash
scripts/build_model.sh alphafold2
scripts/smoke_model.sh alphafold2                                   # /health, /metadata, /run, /results
protops models inspect protops-model-alphafold2:latest   # its tasks and bleaching recipe
```

A hands-on walk-through with an analysis notebook: [examples/alphafold2](../../examples/alphafold2/README.md).

## Bleaching recipe

What protops does to every input before sending it to this model (see
[bleaching](../../docs/deep-dives/bleaching.md)). Generated from `INFO` in `main.py`
(`PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc`); don't edit by hand.

<!-- recipe:start -->
| # | Step | Works on | Settings | What it does |
|---|---|---|---|---|
| 1 | `strip_gaps` | sequence | defaults | Remove whitespace, alignment gaps (`-`, `.`) and a trailing stop (`*`), and uppercase. |
| 2 | `reject_outside_alphabet` | sequence | defaults | Skip the item if a letter isn't in `alphabet`, naming it and its position (it never deletes or changes one). |
<!-- recipe:end -->

## Tests

```bash
pipenv run pytest -q tests/models/test_alphafold2.py    # task methods with a fake model: no weights, no Docker
```
