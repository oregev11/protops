# esm2

**ESM-2** ([Lin et al. 2023](https://www.science.org/doi/10.1126/science.ade2574)), the 650M checkpoint
`facebook/esm2_t33_650M_UR50D` from the Hugging Face Hub, weights baked into the image. A protein
language model: it scores how natural a sequence looks, with no structure needed. It's the worked
example of the `/create-model-wrapper` skill.

Two ways to score, chosen with `--param mode=regular|masked` (default `regular`):

- **`regular`**: one unmasked forward pass; the model sees each residue it predicts. Cheap (one pass per sequence).
- **`masked`**: [masked marginals](https://doi.org/10.1101/2021.07.09.450648) (Meier et al. 2021). Each position is masked
  once and that pass gives a log-probability for all 20 residues, so the 19 substitutions of a position cost nothing extra.
  One pass per position.

| Task | Input items | Output | Params |
|---|---|---|---|
| `score`, `mode=regular` (default) | sequences (any structure is ignored) | `esm2_ll`: mean per-residue log-likelihood from one unmasked pass, higher = more natural; `esm2_perplexity` = exp(−ll) | none |
| `score`, `mode=masked` | sequences | `esm2_pll`: mean over positions of log P(true residue \| the rest); `esm2_pll_perplexity` = exp(−pll) | `mode=masked` |
| `score`, `mode=masked` + `wildtype` | sequences of the same length as the wild type | `esm2_mm`: sum over the substituted positions of log P(mutant) − log P(wild type), negative = ESM-2 likes it less than the wild type. Substitutions are scored independently (no interactions); the wild type's passes run once per run and serve every item | `wildtype=<sequence>` (implies `mode=masked`) |

An item without a sequence, or with a length that does not match `wildtype`, comes back as an item
error (so does a bad `mode`), and the run carries on.

**Read the scores with care.** Natural sequences beat shuffled ones in both modes (ubiquitin vs the
same residues shuffled: `esm2_pll` −0.58 vs −2.97, perplexity 1.78 vs 19.5). Low-complexity repeats such
as poly-G look almost perfect in both (`esm2_pll` −0.005): treat them as false positives. A sequence of L
residues costs L passes in `masked` mode (batches of 32): about 85 s for 76 residues on 4 CPU cores, so use a GPU for a library.

```bash
protops run submit --model esm2 --task score --sequences library.fasta --start-runner                        # regular
protops run submit --model esm2 --task score --sequences library.fasta --param mode=masked --start-runner    # masked
protops run submit --model esm2 --task score --sequences mutants.fasta --param wildtype=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG --start-runner
```

```bash
protops run submit --model esm2 --task score --sequences library.fasta --start-runner
protops run submit --model esm2 --task score --sequences mutants.fasta --param wildtype=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG --start-runner
```

```bash
protops build esm2    # builds protops-hf-base first if this machine has none
SMOKE_HEALTH_WAIT=60 scripts/smoke_model.sh esm2                # /health, /metadata, /run, /results
protops models inspect protops-model-esm2:latest   # its tasks and bleaching recipe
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
pipenv run pytest -q tests/models/test_esm2.py    # task methods with a fake model: no weights, no Docker
```

## Hardware
| Task / mode | Peak GPU memory | Smallest GPU | EC2 type | Basis |
|---|---|---|---|---|
| `score`, `regular`, 6 sequences of 76 residues | 2573 MiB | T4 (16 GB) | `g4dn.xlarge` | measured, RUN-166: 1.2 s |
| `score`, `masked`, 2 sequences of 76 residues | 2808 MiB | T4 (16 GB) | `g4dn.xlarge` | measured, RUN-167: 13.5 s |
| `score`, `masked` + `wildtype`, 6 mutants of 76 residues | 2808 MiB | T4 (16 GB) | `g4dn.xlarge` | measured, RUN-168: 3.1 s |
CPU: `regular` is fast enough; `masked` takes about 85 s to 130 s for one 76-residue sequence on 4 cores (measured locally), against about 7 s on the T4. Image 12.7 GB on disk (4.5 GB in ECR): the 650M weights on top of the CUDA torch. Sequences up to 1022 residues were not run.
