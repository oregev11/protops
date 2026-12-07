"""The mock image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).
"""

from mock_model.adapter import MockAdapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="mock-model",
    version="0.2.0",  # 0.2: score and generate in one model
    prep=[
        {"step": "keep_chains", "chains": "protein"}, {"step": "first_altloc"},
        {"step": "drop_water"}, {"step": "drop_hetatm"},                   # structures: protein only, no clutter
        {"step": "strip_gaps"}, {"step": "reject_outside_alphabet"},       # sequences: 20 standard AAs (the default)
        {"step": "max_length", "limit": 2000},
    ],
)

if __name__ == "__main__":
    serve(MockAdapter(), INFO)
