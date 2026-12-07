"""Structure bleaching steps against a fixture with every kind of clutter."""

import io

import pytest
from Bio.PDB import PDBParser

from protops_prep import Rejected
from protops_prep.structure import drop_hetatm, drop_water, first_altloc, keep_chains


def residues(text: str) -> list[tuple[str, str]]:
    """(chain, residue name) for every residue in `text`."""
    structure = PDBParser(QUIET=True).get_structure("t", io.StringIO(text))
    return [(r.get_parent().id, r.resname.strip()) for r in structure.get_residues()]


def test_drop_water_removes_only_water(mixed_pdb):
    text, note = drop_water(mixed_pdb)
    assert note == "removed 3 HOH"
    assert ("A", "HOH") not in residues(text) and ("A", "HEM") in residues(text)


def test_drop_hetatm_removes_ligands_and_ions_but_not_water(mixed_pdb):
    text, note = drop_hetatm(mixed_pdb)
    assert note == "removed 1 HEM, 1 SO4"
    assert {"HEM", "SO4"}.isdisjoint(name for _, name in residues(text))
    assert ("A", "HOH") in residues(text)


def test_drop_hetatm_keeps_the_names_asked_for(mixed_pdb):
    text, note = drop_hetatm(mixed_pdb, keep=["hem"])
    assert note == "removed 1 SO4" and ("A", "HEM") in residues(text)


def test_keep_chains_protein_drops_the_dna_chain_and_names_it(mixed_pdb):
    text, note = keep_chains(mixed_pdb)
    assert note == "dropped chain C (DNA)"
    assert {chain for chain, _ in residues(text)} == {"A"}


def test_keep_chains_by_name_and_a_missing_chain_is_a_reason_to_skip(mixed_pdb):
    text, note = keep_chains(mixed_pdb, chains="C")
    assert note == "dropped chain A (protein)"
    with pytest.raises(Rejected, match=r"chain B not in the structure \(it has A, C\)"):
        keep_chains(mixed_pdb, chains="A,B")


def test_first_altloc_keeps_one_position_per_atom(mixed_pdb):
    text, note = first_altloc(mixed_pdb)
    assert note == "dropped 1 alternate atom position"
    lys_ca = [line for line in text.splitlines() if line.startswith("ATOM") and " CA " in line and "LYS" in line]
    assert len(lys_ca) == 1 and lys_ca[0][16] == " "  # one CA, altloc column blanked
    assert "6.000   1.000" in lys_ca[0]  # the A position, not B


@pytest.mark.parametrize("step_fn", [drop_water, drop_hetatm, first_altloc, keep_chains])
def test_a_step_with_nothing_to_do_returns_the_text_untouched(step_fn):
    clean = "ATOM      1  CA  MET A   1       0.000   1.000   0.000  1.00 20.00           C\nEND\n"
    assert step_fn(clean) == (clean, None)


def test_a_structure_without_protein_is_rejected_by_keep_chains(mixed_pdb):
    dna_only, _ = keep_chains(mixed_pdb, chains="C")
    with pytest.raises(Rejected, match="no protein chain"):
        keep_chains(dna_only)


# complete_backbone: rebuild N, C, O from the CA trace of a real protein (ubiquitin, examples/alphafold2/1ubq.pdb)
UBQ = (__import__("pathlib").Path(__file__).parents[2] / "examples/alphafold2/1ubq.pdb").read_text()


def backbone_atoms(text: str) -> dict:
    structure = PDBParser(QUIET=True).get_structure("t", io.StringIO(text))
    return {(r.get_parent().id, r.id[1], a.get_id()): a.coord for r in structure.get_residues() if r.id[0] == " "
            for a in r if a.get_id() in ("N", "CA", "C", "O")}


def only_ca(text: str) -> str:
    return "".join(line for line in text.splitlines(True) if line.startswith("ATOM") and line[12:16].strip() == "CA")


def test_complete_backbone_rebuilds_n_c_o_close_to_the_real_ones():
    from protops_prep.structure import complete_backbone

    native = backbone_atoms(UBQ)
    text, note = complete_backbone(only_ca(UBQ))

    rebuilt = backbone_atoms(text)
    assert note == f"built {3 * 76} backbone atoms (N, C, O) from the C-alpha trace (approximate)"
    for atom, limit in (("N", 0.5), ("C", 0.8), ("O", 2.0)):   # RMSD in Å; a held-out set gave 0.29 / 0.51 / 1.4
        keys = [k for k in native if k[2] == atom]
        rmsd = (sum(((rebuilt[k] - native[k]) ** 2).sum() for k in keys) / len(keys)) ** 0.5
        assert rmsd < limit, (atom, rmsd)
    assert all(abs(((rebuilt[("A", i, "N")] - rebuilt[("A", i, "CA")]) ** 2).sum() ** 0.5 - 1.46) < 0.35 for i in range(2, 70))   # bond lengths stay sane


def test_complete_backbone_leaves_a_complete_chain_and_the_names_alone():
    from protops_prep.structure import complete_backbone

    assert complete_backbone(UBQ) == (UBQ, None)
    text, _ = complete_backbone(only_ca(UBQ).replace("MET", "ALA"))
    assert {name for _, name in residues(text)} <= {"ALA", "GLN", "ILE", "PHE", "VAL", "LYS", "THR", "LEU", "PRO", "GLU", "SER", "ASP", "ARG", "GLY", "HIS", "ASN", "TYR"}


def test_complete_backbone_does_not_bridge_a_gap_in_the_chain():
    from protops_prep.structure import complete_backbone

    lines = only_ca(UBQ).splitlines(True)
    far = [line[:30] + f"{float(line[30:38]) + 40:8.3f}" + line[38:] if int(line[22:26]) > 40 else line for line in lines]   # move residues 41+ away
    text, _ = complete_backbone("".join(far))

    atoms = backbone_atoms(text)
    last, first = atoms[("A", 40, "C")], atoms[("A", 41, "N")]
    assert ((last - first) ** 2).sum() ** 0.5 > 20 and len(atoms) == 4 * 76


def test_complete_backbone_is_a_registered_structure_step():
    from protops_prep.registry import get_step

    assert get_step("complete_backbone").kind == "structure"
