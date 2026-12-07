"""The rfdiffusion image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from rfdiffusion.adapter import RfdiffusionAdapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="rfdiffusion",
    version="v1.1.0",
    prep=[  # structures: the protein chains only, one position per atom; sequences (the unconditional length): the 20 letters
        {"step": "keep_chains", "chains": "protein"},
        {"step": "first_altloc"},
        {"step": "drop_water"},
        {"step": "drop_hetatm"},
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},
    ],
)

if __name__ == "__main__":
    serve(RfdiffusionAdapter(), INFO)
