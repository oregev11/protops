"""The ESMFold example's RMSD script: exact on a rotated copy, honest on a shaken one, loud on a wrong protein."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2] / "examples" / "esmfold"
spec = importlib.util.spec_from_file_location("rmsd_to_crystal", ROOT / "rmsd_to_crystal.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def write_fold(path: Path, xyz: np.ndarray) -> Path:
    """A minimal PDB with one CA per residue."""
    path.write_text("".join(f"ATOM  {i:5d}  CA  ALA A{i:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00           C\n"
                            for i, (x, y, z) in enumerate(xyz, 1)))
    return path


def test_a_rotated_and_moved_copy_of_the_crystal_has_zero_rmsd(tmp_path):
    crystal = script.read_ca(script.CRYSTAL)
    turn = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    fold = write_fold(tmp_path / "fold.pdb", crystal @ turn.T + [5.0, -3.0, 10.0])

    assert script.main([str(fold)]) == pytest.approx(0.0, abs=0.01)


def test_a_shaken_copy_has_an_rmsd_near_the_shake(tmp_path):
    crystal = script.read_ca(script.CRYSTAL)
    shaken = crystal + np.random.default_rng(0).normal(0, 1.0, crystal.shape)

    assert 1.0 < script.main([str(write_fold(tmp_path / "fold.pdb", shaken))]) < 2.5   # sigma 1 A per axis -> about 1.7 A


def test_another_protein_is_refused_with_both_lengths(tmp_path):
    with pytest.raises(SystemExit, match="has 3 C-alpha atoms"):
        script.main([str(write_fold(tmp_path / "fold.pdb", np.zeros((3, 3))))])
