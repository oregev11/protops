"""The openfold3 image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from openfold3.adapter import Openfold3Adapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="openfold3",
    version="openfold3-0.5.1-openbind-0",
    prep=[  # a protein sequence in the 20 standard letters; no length limit here (long sequences just need more GPU memory)
        {"step": "strip_gaps"},
        {"step": "reject_outside_alphabet"},
    ],
)

if __name__ == "__main__":
    serve(Openfold3Adapter(), INFO)
