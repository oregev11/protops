"""Score a PDB with Rosetta's ref2015 *without relaxing it*: the "before" energy for the rosetta_relax example.

Runs inside the rosetta_relax image (PyRosetta lives only there), on the same cleaned input the relax run sees (protein atoms,
first alternative location, no water or ligands) and with the same restraint-free score function the model uses for its
`rosetta_relax_total_score`, so before and after are like for like.

    docker run --rm -v "$PWD/examples/rosetta_relax:/x:ro" protops-model-rosetta-relax:latest python /x/score_input.py /x/1ubq.pdb
Prints one JSON line: {"scorefxn": "ref2015", "total_score": <REU>, "residues": <n>}.
"""

import json
import sys

import pyrosetta

SCOREFXN = "ref2015"


def clean(pdb_text: str) -> str:
    """The protein ATOM lines, first alternative location only: the recipe protops applies before the model sees a structure."""
    return "\n".join(line for line in pdb_text.splitlines() if line.startswith("ATOM") and line[16] in " A") + "\n"


def main(path: str) -> dict:
    pyrosetta.init("-mute all")
    pose = pyrosetta.Pose()
    pyrosetta.rosetta.core.import_pose.pose_from_pdbstring(pose, clean(open(path).read()))
    return {"scorefxn": SCOREFXN, "total_score": float(pyrosetta.create_score_function(SCOREFXN)(pose)), "residues": pose.total_residue()}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1])))
