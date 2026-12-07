**[protops](../README.md)** › [Docs](README.md) › Model licences

# Model licences

protops itself is [MIT](../LICENSE). Each model image under `models/` bakes in **upstream code and weights that keep their own
licences**; building the image means you accept them. This table says what we know and what may go to a **public** registry.

**Default: ship build recipes, not weight-bearing images.** The only image published is the platform image
([release workflow](../.github/workflows/release.yml)); model images are built by whoever runs them. No `models/<name>/` folder vendors
upstream source: each Dockerfile fetches it at a pinned revision.

| Model | Upstream code / weights (fetched by the Dockerfile) | Licence as far as this repo knows | Redistribute the image publicly? |
|---|---|---|---|
| `mock_model` | none: written here | MIT (protops) | yes |
| `proteina` | NVIDIA-Digital-Bio/proteina, pinned commit; weights in the image | **NVIDIA non-commercial: research or evaluation only** (stated in `models/proteina/README.md` and its Dockerfile) | **no**: private registry only |
| `alphafold2` | ColabFold 1.6.1; AlphaFold2 `alphafold2_ptm` parameters | ColabFold MIT; AlphaFold2 parameters CC BY 4.0 (stated in `models/alphafold2/README.md`) | attribution required (CC BY 4.0); check before publishing |
| `esmfold` | `facebook/esmfold_v1` on the Hugging Face Hub, pinned revision | MIT (stated in `models/esmfold/README.md`) | check the model card first |
| `rfdiffusion` | RosettaCommons/RFdiffusion v1.1.0 + its checkpoints | code BSD (stated in the Dockerfile); checkpoints reported as BSD too by third-party model cards, **not confirmed in the upstream LICENSE: confirm before publishing an image** | not until confirmed |
| `esm2` | `facebook/esm2_t33_650M_UR50D` (Hugging Face), pinned revision | reported as MIT on the Hugging Face model card; **confirm on the card** at the pinned revision | not until confirmed |
| `esm_if` | `fair-esm` 2.0.0, `esm_if1_gvp4_t16_142M_UR50` weights | fair-esm code MIT; the `esm_if1` weights are labelled MIT only on third-party mirrors, with no statement found from Meta: **confirm in facebookresearch/esm** | not until confirmed |
| `proteinmpnn` | dauparas/ProteinMPNN (cloned in the Dockerfile) and its checkpoints | code and parameters reported as MIT (the same author's LigandMPNN states it; the ProteinMPNN LICENSE file was not read): **confirm in dauparas/ProteinMPNN** | not until confirmed |
| `openfold3` | `openfold3` 0.5.1 and the OpenBind-0 weights | code Apache-2.0; the OpenFold3-preview weights Apache-2.0 (gated download on Hugging Face); the licence of the **OpenBind-0** weights used here was not found: confirm | not until confirmed |
| `rosetta_relax` | PyRosetta 2026.39 (the wheel from `west.rosettacommons.org`, via a local download or the installer) | **academic and non-profit use only; commercial use needs a Rosetta license** from the University of Washington (stated in `models/rosetta_relax/README.md` and its Dockerfile, which refuses to build without `ACCEPT_ROSETTA_LICENSE=yes`) | **no**: PyRosetta may not be redistributed; private registry for your own use only |

"Confirm" means a search found a statement, but not in the upstream licence file itself; "unverified" means nobody has checked the upstream licence for this table yet: do it before you publish an image, then fill the row
in with the licence and its source. A new model's PR must add its row.
