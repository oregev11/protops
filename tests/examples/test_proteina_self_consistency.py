"""examples/proteina/self_consistency.py: the superposition and the table, on tiny made-up backbones."""

import importlib.util
from pathlib import Path

import numpy as np

SPEC = importlib.util.spec_from_file_location("self_consistency", Path(__file__).parents[2] / "examples/proteina/self_consistency.py")
sc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sc)


def pdb(points):
    return "".join(f"ATOM  {i:5d}  CA  ALA A{i + 1:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00           C\n" for i, (x, y, z) in enumerate(points))


HELIX = np.c_[2.3 * np.cos(np.arange(20) * 1.745), 2.3 * np.sin(np.arange(20) * 1.745), 1.5 * np.arange(20)]


def test_rmsd_ignores_pose_and_sees_a_real_difference():
    turn = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    assert sc.rmsd(HELIX, HELIX @ turn.T + 7) < 1e-6
    assert sc.rmsd(HELIX, HELIX * [1, 1, 1.5]) > 1.0
    assert sc.rmsd(HELIX, HELIX * [1, 1, -1]) > 0.5   # a mirror image is not the same shape


def test_the_table_pairs_each_fold_with_the_design_its_sequence_was_made_for(tmp_path, capsys):
    (tmp_path / "designs").mkdir(); (tmp_path / "folds").mkdir()
    (tmp_path / "designs/STR-1.pdb").write_text(pdb(HELIX))
    (tmp_path / "folds/STR-9.pdb").write_text(pdb(HELIX + 3))            # a perfect fold
    (tmp_path / "folds/STR-10.pdb").write_text(pdb(HELIX * [1, 1, 1.5]))  # a poor one
    (tmp_path / "d.csv").write_text("id,parents,sequence\n1,STR-1,AAAA\n2,STR-1,GGGG\n")
    (tmp_path / "f.csv").write_text("id,parents,sequence,structure,esmfold_plddt_mean\n1,SEQ-1,AAAA,STR-9,88.0\n2,SEQ-2,GGGG,STR-10,70.0\n")

    assert sc.main([str(tmp_path / "d.csv"), str(tmp_path / "f.csv"), "--designs", str(tmp_path / "designs"), "--folds", str(tmp_path / "folds")]) == 0

    row = capsys.readouterr().out.splitlines()[1].split()
    assert row[:2] == ["STR-1", "2"] and float(row[2]) < 0.01 and float(row[4]) == 88.0 and row[5] == "1/2"
