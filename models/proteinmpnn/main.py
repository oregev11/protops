"""The proteinmpnn image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from proteinmpnn.adapter import ProteinmpnnAdapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="proteinmpnn",
    version="v_48_020",
    prep=[
        {"step": "keep_chains", "chains": "protein"},  # the backbone to design for / score against
        {"step": "first_altloc"},
        {"step": "drop_water"},
        {"step": "drop_hetatm"},                       # ligands and ions: the design near them is `fixed_positions`, set by the user
        {"step": "complete_backbone"},                 # a C-alpha-only backbone (Proteina) gets N, C, O built; a full one is untouched
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},           # the 20 standard amino acids
    ],
)

if __name__ == "__main__":
    serve(ProteinmpnnAdapter(), INFO)
