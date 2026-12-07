"""The esm2 image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from esm2.adapter import Esm2Adapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="esm2",
    version="esm2_t33_650M_UR50D",
    prep=[
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},       # the 20 standard amino acids
        {"step": "max_length", "limit": 1022},     # ESM-2's context: 1024 tokens, less <cls> and <eos>
    ],
)

if __name__ == "__main__":
    serve(Esm2Adapter(), INFO)
