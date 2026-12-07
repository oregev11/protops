"""The alphafold2 image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from alphafold2.adapter import Alphafold2Adapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="alphafold2",
    version="colabfold-1.6.1-alphafold2_ptm",
    prep=[
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},       # the 20 standard amino acids
    ],
)

if __name__ == "__main__":
    serve(Alphafold2Adapter(), INFO)
