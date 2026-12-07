# esm-if

**ESM-IF** (inverse folding, [Hsu et al. 2022](https://www.biorxiv.org/content/10.1101/2022.04.10.487779)),
`esm_if1_gvp4_t16_142M_UR50` from [fair-esm](https://github.com/facebookresearch/esm), weights baked
into the image. The first real model in protops, and it does **two tasks**:

| Task | Input items | Output | Params |
|---|---|---|---|
| `generate` | structures (one backbone each) | `num_samples` designed sequences per structure, `parent_id` = the item | `num_samples` (1), `temperature` (1.0), `chain` (first chain), `seed` (none), `design_positions` (none = the whole chain) |
| `score` | (sequence, structure) pairs: N × N or N × 1 | `esm_if_ll` (mean per-residue log-likelihood, higher = better fit) and `esm_if_perplexity` = exp(−ll) (lower = better) | `chain` (first chain) |

**Region design.** `--param design_positions=121,186,200-205` redesigns only those residues (the
structure's own residue numbers, ranges inclusive) and keeps every other residue as in the structure.
A number that isn't a residue of the chain comes back as an item error naming the chain's range. Used by
the [PETase example](../../examples/petase/README.md).

A sequence whose length doesn't match the backbone, or an item without a structure, comes
back as an item error; the run carries on. Runs on CPU for small batches (no GPU needed). The image has a CUDA PyTorch and the adapter moves the model to the GPU when one is visible (`esm_if runs on cuda` in the log; its own sampling and scoring calls, because fair-esm's build CPU tensors). The same seed gives different samples on a GPU than on a CPU. Checked on the hub's T4, see Hardware.

```bash
protops build esm_if    # builds protops-hf-base first if this machine has none, then this image
SMOKE_HEALTH_WAIT=120 SMOKE_STRUCTURE=tests/protops_catalog/fixtures/pdb_1CRN.pdb scripts/smoke_model.sh esm_if 8792 generate   # ~60 s to load on CPU
protops models inspect protops-model-esm-if:latest                  # its tasks and bleaching recipe
```

The step-by-step versions are in the tutorials: [Tutorial 1](../../docs/tutorials.md#tutorial-1-your-first-run-on-your-laptop) scores 8 crambin sequences with ESM-IF, and [Tutorial 4](../../docs/tutorials.md#tutorial-4-your-own-protein-from-genbank--pdb-to-scored-designs) designs and scores sequences for your own protein.

```mermaid
flowchart LR
    %% INPUT
    Structure["🧬 backbone (bleached PDB)"]
    Sequence["🔤 sequence"]

    %% APPLICATION
    subgraph Image["protops-model-esm-if"]
        Load["⚙️ load(): weights once"]
        Gen["@task generate<br/>model.sample()"]
        Score["@task score<br/>score_sequence()"]
    end

    %% DATA
    Designs[("🧪 designed sequences<br/>parent_id = item")]
    Metrics[("📊 esm_if_ll · esm_if_perplexity")]

    %% FLOW
    Load --> Gen
    Load --> Score
    Structure --> Gen --> Designs
    Structure --> Score
    Sequence --> Score --> Metrics

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class Load,Gen,Score app
    class Designs,Metrics data
    class Structure,Sequence client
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
pipenv run pytest -q tests/models/test_esm_if.py    # task methods with a fake model: no torch, no weights
PROTOPS_REAL_MODELS=1 pipenv run pytest -q tests/integration/test_real_esm_if.py   # the real image through protops (opt-in, ~1 min)
```

## Hardware
| Task / mode | Peak GPU memory | Smallest GPU | EC2 type | Basis |
|---|---|---|---|---|
| `score`, crambin (46 residues, 8 sequences) | 623 MiB | T4 (16 GB) | `g4dn.xlarge` | measured, RUN-157: 1.0 s on the T4, 17.9 s on a CPU; scores equal the CPU's to 1e-5 |
| `generate`, crambin, 8 samples | 623 MiB | T4 (16 GB) | `g4dn.xlarge` | measured, RUN-158: 4.1 s |
Longer backbones use more memory (not measured). CPU: works (about 2 s per score on 4 cores). Image 12 GB on disk (4.4 GB in ECR) since the CUDA torch.
