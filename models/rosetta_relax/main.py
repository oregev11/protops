"""The rosetta_relax image's entry point: its identity and bleaching recipe (`INFO`), then `serve()`.

`INFO` is a module constant so tools can read the recipe without starting the server
(`python -m protops_prep.dev_doc` writes it into this model's README).

LICENSE: Rosetta/PyRosetta is free only for academic and non-profit use; commercial users need a proper Rosetta license.
"""

from rosetta_relax.adapter import RosettaRelaxAdapter
from protops_model_harness import ModelInfo, serve

INFO = ModelInfo(
    name="rosetta-relax",
    version="pyrosetta-ref2015",
    prep=[  # structure in, structure out: a clean single protein model; no sequence steps
        {"step": "keep_chains", "chains": "protein"},
        {"step": "first_altloc"},
        {"step": "drop_water"},
        {"step": "drop_hetatm"},                       # ligands and ions have no ref2015 parameters by default
    ],
)

if __name__ == "__main__":
    serve(RosettaRelaxAdapter(), INFO)
