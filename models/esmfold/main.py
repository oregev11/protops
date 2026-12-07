"""The esmfold image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from esmfold.adapter import EsmfoldAdapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="esmfold",
    version="esmfold_v1",
    prep=[
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},       # the 20 standard amino acids
        {"step": "max_length", "limit": 1022},     # the folding trunk's position limit; memory runs out earlier on a small GPU
    ],
)

if __name__ == "__main__":
    serve(EsmfoldAdapter(), INFO)
