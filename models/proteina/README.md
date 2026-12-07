# proteina

[Proteina](https://github.com/NVIDIA-Digital-Bio/proteina) (NVIDIA, ICLR 2025, [arXiv:2503.00710](https://arxiv.org/abs/2503.00710)) is a
flow-matching generator of protein **backbones**: it samples new C-alpha traces of 50-256 residues, optionally steered by a CATH fold class
or by a functional motif to keep. Pinned commit `a44b407`; the weights are baked into the image (25 GB).

**It makes backbones, not sequences.** The output PDB has C-alpha atoms only, every residue `ALA` (that is all upstream's writer emits), and
the returned `sequence` is just `A` x length. ProteinMPNN's recipe builds the missing N, C and O (`complete_backbone`, approximate), so a design can go on to sequence design and a fold check (`examples/proteina`, section 4).

**Licence.** Code, weights and data files are NVIDIA's non-commercial licence (research or evaluation only). The image holds the weights:
keep it in a private registry and never publish it.

One task, five modes (`mode` param; default `unconditional` for a sequence item, `motif_scaffolding` for an item that has a structure):

| Task | Mode | Input item | Output | Params |
|---|---|---|---|---|
| `generate` | `unconditional` | a sequence: only its **length** is used (50-256) | `num_samples` backbones per item (200M or 60M model) | `num_samples`=1, `seed`=0, `model`=200m or 60m, `sampling`=sde or ode, `noise_scale`, `max_batch`=5 |
| `generate` | `fold_class` | a sequence (its length), plus `cath_code` | backbones of that CATH class (200M model) | the above (not `model`), `cath_code` (`1.x.x.x`, `2.60.x.x`, `3.40.50.x`: C, C.A or C.A.T), `guidance_weight` (classifier-free guidance, 1 = off) |
| `generate` | `motif_scaffolding` | a structure (the motif PDB) | scaffolds that keep the motif; adds the `proteina_motif_rmsd` score | `contigs` (e.g. `10-20/A13-16/10-20`), `motif_min_length`, `motif_max_length`, `segment_order` |
| `generate` | `autoguidance` | a sequence (its length, 50-256) | backbones from the 400M model (v1.4) steered away from its early checkpoint (v1.8) | `guidance_weight`=2, `sampling`=ode (default here), optional `cath_code`, `num_samples`, `seed`, `max_batch` |
| `generate` | `long_chain` | a sequence (its length, **300-800**) | long backbones (v1.6), `noise_scale` 0.35, one sample at a time | `num_samples`, `seed`, `sampling`, `noise_scale`, `max_batch`=1 |

Every sample is stored against its input item (`parent_id`). Bad items (length out of range, unknown CATH class, contigs upstream cannot
satisfy, GPU out of memory) become item errors and the run goes on. The 400M, weak and long-chain checkpoints load on first use, not at startup.
Unknown CATH classes are refused up front: upstream would silently read them as "no label".

Hardware: a T4 (16 GB) runs all modes. It also runs on CPU (a 60-residue 60M sample finished in a few minutes): fine for a check, not for a run.

```bash
protops build proteina
scripts/smoke_model.sh proteina                                   # /health, /metadata, /run, /results
protops models inspect protops-model-proteina:latest   # its tasks and bleaching recipe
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
| 5 | `strip_gaps` | sequence | defaults | Remove whitespace, alignment gaps (`-`, `.`) and a trailing stop (`*`), and uppercase. |
| 6 | `reject_outside_alphabet` | sequence | defaults | Skip the item if a letter isn't in `alphabet`, naming it and its position (it never deletes or changes one). |
<!-- recipe:end -->

## Tests

```bash
pipenv run pytest -q tests/models/test_proteina.py    # task methods with a fake model: no weights, no Docker
```

Human-runnable examples for each mode, on a laptop or the hub: [`examples/proteina`](../../examples/proteina/README.md).
