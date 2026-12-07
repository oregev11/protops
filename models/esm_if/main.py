"""The esm-if image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from esm_if.adapter import EsmIfAdapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="esm-if",
    version="esm_if1_gvp4_t16_142M_UR50",
    prep=[
        {"step": "keep_chains", "chains": "protein"},  # one backbone to design for / score against
        {"step": "first_altloc"},                      # one position per atom
        {"step": "drop_water"},
        {"step": "drop_hetatm"},                       # ligands and ions aren't part of the backbone
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},           # the 20 standard amino acids
    ],
)

if __name__ == "__main__":
    serve(EsmIfAdapter(), INFO)
