# openfold3

**OpenFold3** ([AlQuraishi lab, `aqlaboratory/openfold-3`](https://github.com/aqlaboratory/openfold-3), Apache-2.0 code), an open
reproduction of AlphaFold3's architecture, release 0.5.1 with the **OpenBind-0** weights (`of3-ob-2025-06-30-174k.pt`, 2.3 GB, baked
into the image). It predicts a biomolecular structure from sequence. This image folds **one protein chain per sequence, with no MSA by default**
(`"use_msas": false`): no alignment search, so no network and no sequence databases, the same mode as [alphafold2](../alphafold2/README.md)
and comparable with it. With `--param msa=@file.a3m` it folds with a **precomputed alignment** instead (below). Ligands, DNA/RNA and multi-chain complexes are not exposed yet.
Cite OpenFold3-preview and AlphaFold3 when you use it (the repo asks for both).

**Fold is a `generate` task**, like alphafold2: the output keeps the input's `item_id` and carries the PDB, so the structure is stored
against the input sequence and **no second sequence row is created** (contract: `src/protops_model_harness/adapter.py`).

| Task | Input items | Output | Params |
|---|---|---|---|
| `generate` | sequences (a structure on the item is ignored) | one PDB per sequence, plus `openfold3_plddt_mean` (mean pLDDT, 0-100, higher = more confident) and `openfold3_ptm` (0-1) | `num_samples` (diffusion samples per sequence, the best by OpenFold3's ranking score is kept; default 1), `seed` (0), `low_mem` (true = the `low_mem` preset; default false), `msa` (an a3m text, below; default none) |

**With an MSA (`msa`).** `protops run submit --model openfold3 --task generate --sequences S --param msa=@dhaa.a3m --gpu L40S`:
the file's text (`@path` is read by the CLI) is written next to the query and given to **every** sequence of the run, so it is for point
mutants of one protein: one wild-type alignment serves them all (OpenFold3's own rule: the first row may differ from the sequence at one
residue or at up to 10% of the residues). Format: a3m, first row = the query, `-` for gaps, lowercase = insertions (an aligned FASTA with no
lowercase is a valid a3m); Stockholm is not accepted here. A sequence of another length, or under 90% identical to the first row, comes
back as an item error with that reason and the others are still folded. Still offline: the alignment is a local file, no MSA server is
called, nothing is searched. **Checked on the hub (L40S, 2026-11-25):** DhaA (296 aa), same seed: no MSA pLDDT 39.6 / pTM 0.34 (RUN-45); with the first 256 rows of its alignment
pLDDT 93.6 / pTM 0.96 (RUN-46). Confidence only: the RMSD to the crystal structure was not computed. A local CPU check on a 31-residue peptide
with a hand-made 4-row MSA also ran (pLDDT 79.9 -> 89.2), which shows the path works, not that such an MSA helps.
Try it: [examples/openfold3/msa](../../examples/openfold3/msa/run.sh).

An item without a sequence, or one OpenFold3 failed on (out of memory, say), comes back as an item error that carries the reason from
OpenFold3's error log, and the other items of the run keep their folds (`run_openfold` logs a failed query and exits 0).
Sequences are folded 16 per `run_openfold` call (the weights load once per call).

**Checked on the real model** (CPU, 4 cores, `openfold3==0.5.1`, `num_samples=1`, `seed=0`): ubiquitin (1UBQ, 76 residues, no MSA) gave
`openfold3_plddt_mean=80.5`, `openfold3_ptm=0.76` and **0.85 A C-alpha RMSD to the crystal structure**, in 22 min (28 min through the adapter in the image, same scores to 6 digits). alphafold2 on the same
protein (`model=4`, `num_recycles=6`) gave pLDDT 91.0 and 0.76 A. One protein and one seed: a data point, not a benchmark.

**Hardware (read this before a campaign).** The image is 14.7 GB on disk (torch with CUDA 13 libraries, 2.3 GB of weights).
- The upstream docs ask for a GPU with 32 GB (tested on A100 40 GB). **Checked on the cloud hub's T4 (16 GB, 2026-11-04, RUN-56):**
  a 76-residue fold takes 1 min 36 s with the Triton kernels on, default parameters (pLDDT 81.2, pTM 0.77, 0.62 Å to 1UBQ). Triton
  compiles a small C stub at run time, so the image needs `gcc` (it was missing on the first T4 run: the fold failed on every item and
  the run still read `succeeded`). Longer chains and `num_samples` > 1 on 16 GB are not tried: use `low_mem=true` or a bigger GPU.
- It runs on a CPU, slowly (on a CPU, call the adapter in the container instead of the smoke script, as in the check above): the adapter then writes `accelerator: cpu` and turns the Triton kernels off (they are on by default and
  die with `0 active drivers` without a GPU). 22-28 min for 76 residues.
- torch 2.15 ships CUDA 13 libraries as wheels, so a GPU host needs a driver new enough for CUDA 13 (alphafold2 once failed on a T4 for a
  CUDA-library reason). A T4 worked with the hub's current driver (RUN-56).
- The image is offline at run time, **checked**: the fold above also ran through the adapter in the container with `docker run --network none`.
  The checkpoint is passed by path; no MSA server or template is used (a given MSA is a local file).
- **Weights licence:** the repo and the Hugging Face card (OpenFold3-preview) say Apache-2.0; no source states a licence for the OpenBind-0
  checkpoint by name. Check before commercial use.

A hands-on walk-through with an analysis notebook: [examples/openfold3](../../examples/openfold3/README.md).

```bash
scripts/build_model.sh openfold3
scripts/smoke_model.sh openfold3                                   # /health, /metadata, /run, /results: needs a GPU (it stops waiting after about 75 s)
protops models inspect protops-model-openfold3:latest   # its tasks and bleaching recipe
```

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
pipenv run pytest -q tests/models/test_openfold3.py    # task methods with a fake model: no weights, no Docker
```
