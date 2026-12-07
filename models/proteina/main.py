"""The proteina image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from proteina.adapter import ProteinaAdapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="proteina",
    version="proteina-a44b407",
    prep=[  # structures (the motif): protein chains, one position per atom; sequences (the design length): the 20 letters
        {"step": "keep_chains", "chains": "protein"},
        {"step": "first_altloc"},
        {"step": "drop_water"},
        {"step": "drop_hetatm"},
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},
    ],
)

if __name__ == "__main__":
    serve(ProteinaAdapter(), INFO)
