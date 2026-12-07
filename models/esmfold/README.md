# esmfold

**ESMFold** ([Lin et al. 2023](https://www.science.org/doi/10.1126/science.ade2574)), `facebook/esmfold_v1`
from the Hugging Face Hub (MIT), with its weights baked in at a pinned revision and checked against their SHA-256 ([model card](https://huggingface.co/facebook/esmfold_v1)). It predicts a protein's 3D
structure from the sequence alone: no alignment search, so one fast forward pass per sequence. It is the cheap
first filter for designed sequences ("does this fold?"), and the first model whose output is a structure.

**Fold is a `generate` task.** The output keeps the input's `item_id` and carries the PDB, so the structure is
stored against the input sequence and **no second sequence row is created** (contract: `src/protops_model_harness/adapter.py`,
test: `tests/protops_service/test_page_writer.py`). A fold run therefore produces no sequences:
`--sequences RUN-<fold>` does not work; read its structures.

| Task | Input items | Output | Params |
|---|---|---|---|
| `generate` | sequences (a structure on the item is ignored) | one PDB per sequence, plus `esmfold_plddt_mean` (mean pLDDT over the real atoms, rescaled to 0-100, higher = more confident) and `esmfold_ptm` (0-1) | `num_recycles` (default: the model's own), `chunk_size` (default none; e.g. 64 lowers GPU memory for long sequences) |

An item without a sequence, or one that runs out of memory, comes back as an item error and the run carries on.

**Checked on the real model** (CPU, image `protops-model-esmfold` of 2026-10-25): ubiquitin (1UBQ, 76 residues) folded to
**0.79 A C-alpha RMSD from the crystal structure** (mean CA confidence 90 on the 0-100 scale; 845 s). Crambin (1CRN, 46
residues) came out at `esmfold_plddt_mean=48.6` and 7.9 A: a short protein and a hard case, and the low pLDDT said so
(AlphaFold2 single-sequence got 39 and 10 A). Read pLDDT before trusting a fold. The PDB's B-factor column is the model's own
0-1 scale (not 0-100 as in AlphaFold2's files): use the scores, not the B-factors, when comparing the two models.
The "newly initialized `esm.contact_head`" warning at load is expected: the contact head is not used.

**Hardware.** `protops-hf-base` ships a CUDA build of PyTorch (before, a CPU-only one: the adapter never saw a GPU on the hub, see issue #277), and it still runs without a GPU, but slowly: loading took about 8 min and folding 76
residues about 14 min on 4 CPU cores, with the language model converted to bfloat16 (a CPU has no half-precision LayerNorm).
With a CUDA GPU the adapter moves the model there. **Re-checked on the hub's T4 (RUN-159, image of commit f402ff5):** ubiquitin folds in 4.1 s (the harness log says `on cuda: Tesla T4, 8104 MiB peak allocated`), pLDDT 85.80, pTM 0.828, against about 14 min on 4 CPU cores. Peak memory 8.1 GB for 76 residues: a T4 (16 GB) is the smallest GPU; longer chains are not measured. The image is 24.8 GB on disk (10.8 GB in ECR). **Checked on the cloud hub's T4 (16 GB, 2026-11-04, RUN-58):** ubiquitin (76
residues) folds in 45 s end to end, pLDDT 85.8, pTM 0.83, 0.81 Å to 1UBQ, with the same image (17.9 GB on disk). Longer sequences on
16 GB (a few hundred residues) are not tried: use `chunk_size`. The weights file is 8.4 GB, and loading it takes about that much RAM.

**CPU and GPU scores are not bit-identical:** on a CPU the language model runs in bfloat16, on a GPU in half precision, so
the same sequence can get a slightly different pLDDT. Compare scores from one kind of machine.

**Use it** (a protops stack must be up; the full by-hand walk-through with a check against the crystal is
[`examples/esmfold`](../../examples/esmfold/README.md)):
[`examples/esmfold`](../../examples/esmfold/README.md)):

```bash
protops run submit --model esmfold --task generate --param num_recycles=4 --start-runner \
    --sequences seq:MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG   # ubiquitin -> RUN-n
protops run wait RUN-n && protops run result RUN-n --format csv      # esmfold_plddt_mean, esmfold_ptm and the STR-n handle
```

```bash
scripts/build_base.sh hf-base && scripts/build_model.sh esmfold
scripts/smoke_model.sh esmfold                                   # /health, /metadata, /run, /results
protops models inspect protops-model-esmfold:latest   # its tasks and bleaching recipe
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
| 3 | `max_length` | sequence | `limit=1022` | Skip sequences longer than `limit` residues (the model's maximum input). |
<!-- recipe:end -->

## Tests

```bash
pipenv run pytest -q tests/models/test_esmfold.py    # task methods with a fake model: no weights, no Docker
```
