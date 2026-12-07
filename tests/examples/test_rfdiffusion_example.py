"""The RFdiffusion example's backbone check: a clean helix-like chain passes, a torn one shows its break."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2] / "examples" / "rfdiffusion"
spec = importlib.util.spec_from_file_location("check_backbones", ROOT / "check_backbones.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def helix(n: int) -> np.ndarray:
    """C-alpha trace of an ideal alpha helix: 3.8 A between neighbours (radius 2.3 A, 1.5 A rise, 100 degrees a residue)."""
    angle = np.deg2rad(100) * np.arange(n)
    return np.stack([2.3 * np.cos(angle), 2.3 * np.sin(angle), 1.5 * np.arange(n)], axis=1)


def write_pdb(path: Path, xyz: np.ndarray) -> Path:
    path.write_text("".join(f"ATOM  {i:5d}  CA  GLY A{i:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00           C\n"
                            for i, (x, y, z) in enumerate(xyz, 1)))
    return path


def test_an_ideal_helix_has_3_8_angstrom_steps_and_no_break(tmp_path):
    [result] = script.main([str(write_pdb(tmp_path / "helix.pdb", helix(40)))])

    assert result["residues"] == 40 and result["breaks"] == 0
    assert result["step_mean"] == pytest.approx(3.8, abs=0.05)


def test_a_torn_chain_counts_the_break(tmp_path):
    xyz = helix(40)
    xyz[20:] += [30.0, 0.0, 0.0]   # the second half moved away: one step is now far longer than 3.8 A

    [result] = script.main([str(write_pdb(tmp_path / "torn.pdb", xyz))])
    assert result["breaks"] == 1 and result["step_max"] > 20


def test_only_the_first_chain_is_read(tmp_path):
    path = write_pdb(tmp_path / "two.pdb", helix(10))
    path.write_text(path.read_text() + path.read_text().replace(" A ", " B "))

    assert len(script.read_ca(path)) == 10
