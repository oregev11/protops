"""The Proteina example's backbone checker: it tells a helix from a strand from noise, and reads a PDB."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2] / "examples" / "proteina"
spec = importlib.util.spec_from_file_location("check_backbones", ROOT / "check_backbones.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def pdb(ca) -> str:
    return "".join(f"ATOM  {i:5d}  CA  ALA A{i + 1:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00           C\n" for i, (x, y, z) in enumerate(ca))


def helix(n=40):
    t = np.arange(n) * np.radians(100)
    return np.c_[2.3 * np.cos(t), 2.3 * np.sin(t), 1.5 * np.arange(n)]


def strand(n=40):   # a pleated zigzag: 3.8 A steps, i to i+2 about 6.7 A
    return np.c_[np.arange(n) * 3.2, np.where(np.arange(n) % 2, 0.9, -0.9), np.zeros(n)]


def test_an_ideal_helix_is_all_helix_and_a_strand_is_all_strand():
    assert check.secondary_structure(helix())[0] == pytest.approx(1.0)
    h, s = check.secondary_structure(strand())
    assert h == 0.0 and s > 0.9


def coil(n=60, seed=1):
    """A freely rotating chain: 3.8 A steps, 105 degree virtual bond angles, random torsions (no helix or strand preference)."""
    rng = np.random.default_rng(seed)
    points, direction, normal = [np.zeros(3)], np.array([1.0, 0, 0]), np.array([0, 1.0, 0])
    for _ in range(n - 1):
        points.append(points[-1] + 3.8 * direction)
        torsion = rng.uniform(0, 2 * np.pi)
        side = np.cross(direction, normal)
        axis = np.cos(torsion) * normal + np.sin(torsion) * side   # a random unit vector perpendicular to the last bond
        direction, normal = np.cos(np.radians(75)) * direction + np.sin(np.radians(75)) * axis, axis
    return np.array(points)


def test_a_random_coil_has_little_of_either():
    h, s = check.secondary_structure(coil())
    assert h < 0.3 and s < 0.3


def test_summarize_reports_the_chain_geometry():
    row = check.summarize(pdb(helix()))
    assert row["residues"] == 40 and row["breaks"] == 0 and row["clashes"] == 0
    assert row["ca_ca"] == pytest.approx(3.8, abs=0.1) and row["helix"] == pytest.approx(1.0)


def test_a_chain_break_and_a_clash_are_counted():
    broken = helix(20)
    broken[10:] += [30, 0, 0]   # a 30 A jump after residue 9
    assert check.summarize(pdb(broken))["breaks"] == 1
    folded = helix(20)
    folded[15] = folded[3] + [0.5, 0, 0]   # residue 15 on top of residue 3
    assert check.summarize(pdb(folded))["clashes"] >= 1


def test_main_prints_a_table_and_csv(tmp_path, capsys):
    path = tmp_path / "h.pdb"
    path.write_text(pdb(helix()))
    assert check.main([str(path)]) == 0 and "h.pdb" in capsys.readouterr().out
    assert check.main(["--csv", str(path)]) == 0 and capsys.readouterr().out.startswith("file,residues,")
