"""How far is an ESMFold fold from the crystal structure? C-alpha RMSD after the best superposition (Kabsch).

Example (step 3 of examples/esmfold/README.md):
    pipenv run python examples/esmfold/rmsd_to_crystal.py data/esmfold/fold.pdb
    # 76 C-alpha atoms, RMSD to examples/alphafold2/1ubq.pdb: 0.79 A

Below 1 A is nearly the same structure; above 5 A is a different fold. Needs numpy.
"""

import argparse
from pathlib import Path

import numpy as np

CRYSTAL = Path(__file__).resolve().parents[1] / "alphafold2" / "1ubq.pdb"   # ubiquitin, shared with the AlphaFold2 example


def read_ca(path: Path) -> np.ndarray:
    """The C-alpha coordinates (n, 3) of the first chain of a PDB file."""
    atoms = [line for line in Path(path).read_text().splitlines() if line.startswith("ATOM") and line[12:16].strip() == "CA"]
    atoms = [line for line in atoms if line[21] == atoms[0][21]]
    return np.array([[float(line[30:38]), float(line[38:46]), float(line[46:54])] for line in atoms])


def rmsd(a: np.ndarray, b: np.ndarray) -> float:
    """C-alpha RMSD in angstrom between two (n, 3) coordinate sets of equal length, after the best rigid superposition."""
    a0, b0 = a - a.mean(0), b - b.mean(0)
    u, _, vt = np.linalg.svd(a0.T @ b0)
    rotation = u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt
    return float(np.sqrt((((a0 @ rotation) - b0) ** 2).sum(1).mean()))


def main(argv: list[str] | None = None) -> float:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("fold", type=Path, help="the PDB written by `protops structures export`")
    parser.add_argument("--ref", type=Path, default=CRYSTAL, help="the crystal structure (default: ubiquitin, 1UBQ)")
    args = parser.parse_args(argv)
    fold, crystal = read_ca(args.fold), read_ca(args.ref)
    if len(fold) != len(crystal):
        raise SystemExit(f"{args.fold} has {len(fold)} C-alpha atoms, {args.ref} has {len(crystal)}: fold the same protein")
    value = rmsd(fold, crystal)
    print(f"{len(fold)} C-alpha atoms, RMSD to {args.ref.relative_to(Path.cwd()) if args.ref.is_relative_to(Path.cwd()) else args.ref}: {value:.2f} A")
    return value


if __name__ == "__main__":
    main()
