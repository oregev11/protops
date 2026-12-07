# proteinmpnn

**ProteinMPNN** ([Dauparas et al., Science 2022](https://www.science.org/doi/10.1126/science.add2187), MIT) is an
inverse-folding network: given a protein backbone it writes sequences that should fold into it. This image runs the
upstream repo [`dauparas/ProteinMPNN`](https://github.com/dauparas/ProteinMPNN) in-process, pinned to a commit, with
its weights in the image (26 MB per set). It is the design engine of the Sumida et al. 2024 reproduction:
design on a fixed backbone, keep the residues near the ligand, ban cysteine, sample at 0.1-0.3, and check the folds
afterwards (`esmfold`, `alphafold2`). Generating, scoring and the constraints are all here.

| Task | Input items | Output | Params |
|---|---|---|---|
| `generate` | a structure (a backbone) | `num_samples` designed sequences for the chain (or the chains, see `chain`), each linked to its input (`parent_id`), with `proteinmpnn_ll` (mean log-likelihood of the redesigned residues; higher = a better fit) | `num_samples` (1), `temperature` (0.1), `seed`, `chain` (the first; `A,B` designs several chains together, see below), `fixed_positions` (e.g. `121,186,200-205`: the structure's own residue numbers, kept as in the backbone; `A:1-10,B:5` per chain, see below), `omit_aas` (e.g. `C` or `CM`), `noise` (2, 10, **20**, 30: the backbone noise the weights were trained with, in hundredths of a Å; the paper used 20), `weights` (`vanilla`, `soluble`) |
| `score` | a sequence **and** its structure | `proteinmpnn_ll` (mean per residue) and `proteinmpnn_ll_total` (the sum: compare mutants of one protein with this) | `chain`, `seed`, `noise`, `weights` |

An item that can't be run (no backbone, no sequence, a sequence whose length differs from the chain's resolved residues,
`fixed_positions` that name no residue of the chain) comes back as an item error, and the run carries on. Residues the
structure is missing are not designed and are not in the output sequence.

`score` uses one random decoding order per call (upstream's choice): set `seed` to repeat a score, and prefer
the same seed across the sequences you compare.

**Checked on the real model** (crambin 1CRN, 46 residues, CPU, `protops-model-proteinmpnn` image of 2026-10-25): the same
`seed` gives the same designs; `fixed_positions=1-10,30-35` kept those residues identical to the native in all 6 designs;
`omit_aas=C` put no cysteine in the redesigned part; designs were 46-57% identical to the native; `score` gave the native
sequence `proteinmpnn_ll=-1.57`, a design -1.43 and the shuffled native -3.75; `generate`'s `proteinmpnn_ll` for a design
equals `score`'s for the same sequence (-0.854 both). Image build 228 s; a smoke run answers in about 2 s.

**Several chains.** `chain=A,B` designs the chains *together* (each is context for the other). A design is one sequence with the
chains joined by `/`, in chain-letter order (upstream sorts them, whatever order you type), and `proteinmpnn_ll` is over all the
redesigned residues. `fixed_positions` names the chain of each part: `A:1-10,B:5,52A`. A part with no chain (`52A`) belongs to the
first chain you typed; `52` fixes every residue numbered 52, insertion codes included, while `52A` fixes only that one. A chain that is
not being designed cannot be named (an item error). `score` takes one chain.
Checked on the real model on a two-chain test structure (crambin twice, chain B shifted 40 Å): `chain=A,B fixed_positions=A:1-10,B:1-5` kept
`TTCCPSIVAR` on A and `TTCCP` on B in all 3 designs and redesigned the rest; `score` of the native gave -1.38 on chain A, -1.39 on chain B, and
a shuffled sequence -3.80 on chain B.

**Run it yourself:** [`examples/proteinmpnn/`](../../examples/proteinmpnn/README.md) is a by-hand walk-through: design sequences for crambin, download them as a CSV, and look at the alignment, the similarity and the effect of temperature in a notebook (about 20 minutes).

Not covered: one record per chain of a multi-chain design (generated rows cannot carry a shared design id yet), tied positions,
per-residue bias, PSSM bias.

```bash
scripts/build_model.sh proteinmpnn
scripts/smoke_model.sh proteinmpnn                                   # /health, /metadata, /run, /results
protops models inspect protops-model-proteinmpnn:latest   # its tasks and bleaching recipe
```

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
| 5 | `complete_backbone` | structure | defaults | Build the missing N, C and O of a C-alpha-only chain (Proteina output) from its CA trace: approximate, about 0.3 / 0.5 / 1.4 Å off. |
| 6 | `strip_gaps` | sequence | defaults | Remove whitespace, alignment gaps (`-`, `.`) and a trailing stop (`*`), and uppercase. |
| 7 | `reject_outside_alphabet` | sequence | defaults | Skip the item if a letter isn't in `alphabet`, naming it and its position (it never deletes or changes one). |
<!-- recipe:end -->

## Tests

```bash
pipenv run pytest -q tests/models/test_proteinmpnn.py    # task methods with a fake model: no weights, no Docker
```

## Hardware
| Task / mode | Peak GPU memory | Smallest GPU | EC2 type | Basis |
|---|---|---|---|---|
| `generate`, crambin (46 residues), 8 designs | 191 MiB | T4 (16 GB) | `g4dn.xlarge` | measured, RUN-156: 0.7 s |
CPU: works. Image 8.7 GB on disk (3.1 GB in ECR) since the CUDA torch.
