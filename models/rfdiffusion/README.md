`https://github.com/RosettaCommons/RFdiffusion` v1.1.0: de novo **backbone** generation by diffusion (Watson et al., *Nature* 2023,
[10.1038/s41586-023-06415-8](https://www.nature.com/articles/s41586-023-06415-8)). It draws backbones only (N, CA, C, O; every residue
GLY): follow it with `proteinmpnn` for sequences and `alphafold2` to check them. Needs a GPU (no CPU mode); the image bakes in the
Base and Complex_base checkpoints. Wrapped with `/create-model-wrapper`.

| Task | Input items | Output | Params |
|---|---|---|---|
| `generate` | a **sequence** (`unconditional`: only its length is used) or a **structure** (the other modes) | `num_samples` backbone PDBs per item, `parent_id` = the item, stored on a poly-Gly placeholder sequence. No scores | see below |

## Modes (`--param mode=...`)

| `mode` | Item | Also needs | What you get |
|---|---|---|---|
| `unconditional` (default for a sequence) | sequence of the design length | optional `contigs=80-120` (a range) | new backbones of that length |
| `partial_diffusion` (default for a structure) | a backbone | optional `contigs`, `partial_T` (20) | variants of the input: it is noised `partial_T` of `steps` and denoised |
| `motif_scaffolding` | the motif's PDB | `contigs=10-40/A163-181/10-40` | a scaffold around the kept residues |
| `binder` | the target's PDB | `contigs=A1-150/0 70-100`, `hotspot_res=A30,A33` | a new chain that binds the target at the hotspots (Complex_base checkpoint) |

Other params: `num_samples` (1), `steps` (50, `diffuser.T`), `deterministic` (false; true uses RFdiffusion's fixed seed).
Contig syntax: [RFdiffusion README](https://github.com/RosettaCommons/RFdiffusion#motif-scaffolding).

Why a sequence item for `unconditional`: a run with no inputs is rejected at submit today (a plain `--model rfdiffusion:1
--param length=120` is a future version, below).

## Future versions (not implemented)

| Mode / feature | Today |
|---|---|
| `symmetric` (oligomers, `inference.symmetry`) | `mode=symmetric` raises `NotImplementedError` |
| `fold_conditioned` (`scaffoldguided.*`) | `mode=fold_conditioned` raises `NotImplementedError` |
| runs with no input items (unconditional by params only) | needs a platform change at submit |
| `seed` param, `potentials.*` guidance, other checkpoints | not exposed |

## Example

```bash
protops build rfdiffusion                                    # needs a GPU host to run, not to build
protops run submit --model rfdiffusion:1 --task generate --sequences seq:GGGGGGGGGGGGGGGGGGGG... --param num_samples=4   # 4 backbones of that length
protops run submit --model rfdiffusion:1 --task generate --structures STR-3 --param mode=binder \
    --param 'contigs=A1-150/0 70-100' --param hotspot_res=A30,A33
protops run submit --model proteinmpnn:1 --task generate --structures <the new backbones> --param num_samples=8   # then sequences
```

```bash
protops build rfdiffusion
scripts/smoke_model.sh rfdiffusion                                   # /health, /metadata, /run, /results
protops models inspect protops-model-rfdiffusion:latest   # its tasks and bleaching recipe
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
pipenv run pytest -q tests/models/test_rfdiffusion.py    # task methods with a fake model: no weights, no Docker
```
