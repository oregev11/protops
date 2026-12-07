"""Structure bleaching steps: clean a PDB file for a model.

Each step parses the PDB text with Biopython, keeps or drops atoms, and writes it
back out. A step that removes nothing returns the text unchanged, header and all;
one that does change it writes coordinates only (ATOM/HETATM/TER/END), which is
all a model reads.

Example:
    >>> text, note = drop_water(pdb_text)
    >>> note
    'removed 3 HOH'
"""

import io
from collections import Counter

import numpy as np

from Bio.PDB import PDBIO, PDBParser, Select
from Bio.PDB.Atom import Atom
from Bio.PDB.Polypeptide import is_aa
from Bio.PDB.Structure import Structure

from protops_prep.registry import Rejected, step

DNA = {"DA", "DC", "DG", "DT", "DI"}
RNA = {"A", "C", "G", "U", "I"}


def _parse(text: str) -> Structure:
    return PDBParser(QUIET=True).get_structure("item", io.StringIO(text))


def _write(structure: Structure, select: Select) -> str:
    out = io.StringIO()
    pdbio = PDBIO()
    pdbio.set_structure(structure)
    pdbio.save(out, select)
    return out.getvalue()


def _counted(names: Counter) -> str:
    return ", ".join(f"{n} {name}" for name, n in sorted(names.items()))


def _chain_kind(chain) -> str:
    names = {residue.resname.strip() for residue in chain}
    if any(is_aa(residue, standard=False) for residue in chain):
        return "protein"
    if names & DNA:
        return "DNA"
    if names & RNA:
        return "RNA"
    return "no amino acids"


@step("keep_chains", kind="structure")
def keep_chains(text: str, chains: str = "protein") -> tuple[str, str | None]:
    """Keep the protein chains (`chains="protein"`), or only the chains named (`chains="A,B"`)."""
    structure = _parse(text)
    present = {chain.id: _chain_kind(chain) for chain in structure[0]}
    if chains == "protein":
        wanted = {cid for cid, kind in present.items() if kind == "protein"}
        if not wanted:
            raise Rejected("no protein chain in the structure")
    else:
        wanted = {c.strip() for c in chains.split(",") if c.strip()}
        missing = sorted(wanted - set(present))
        if missing:
            raise Rejected(f"chain {', '.join(missing)} not in the structure (it has {', '.join(sorted(present))})")
    dropped = sorted(set(present) - wanted)
    if not dropped:
        return text, None

    class Chains(Select):
        def accept_chain(self, chain):
            return chain.id in wanted

    note = "dropped " + ", ".join(f"chain {cid} ({present[cid]})" for cid in dropped)
    return _write(structure, Chains()), note


@step("first_altloc", kind="structure")
def first_altloc(text: str) -> tuple[str, str | None]:
    """Where an atom has alternative positions, keep only the first one."""
    structure = _parse(text)
    kept = set()  # the one position kept per disordered atom, by object identity
    dropped = 0
    for atom in structure.get_atoms():
        if atom.is_disordered():
            ids = sorted(atom.disordered_get_id_list())
            first = atom.disordered_get(ids[0])
            first.set_altloc(" ")  # the kept atom no longer has alternatives
            kept.add(id(first))
            dropped += len(ids) - 1
    if not dropped:
        return text, None

    class FirstOnly(Select):
        def accept_atom(self, atom):
            return not atom.is_disordered() or id(atom) in kept

    return _write(structure, FirstOnly()), f"dropped {dropped} alternate atom position{'s' * (dropped > 1)}"


@step("drop_water", kind="structure")
def drop_water(text: str) -> tuple[str, str | None]:
    """Remove water molecules (HOH)."""
    structure = _parse(text)
    waters = Counter(r.resname for r in structure.get_residues() if r.id[0] == "W")
    if not waters:
        return text, None

    class NoWater(Select):
        def accept_residue(self, residue):
            return residue.id[0] != "W"

    return _write(structure, NoWater()), f"removed {_counted(waters)}"


@step("drop_hetatm", kind="structure")
def drop_hetatm(text: str, keep: tuple[str, ...] = ()) -> tuple[str, str | None]:
    """Remove ligands and ions (HETATM groups other than water), except the residue names in `keep` (e.g. HEM)."""
    keep_names = {name.upper() for name in ([keep] if isinstance(keep, str) else keep)}
    structure = _parse(text)

    def is_dropped(residue) -> bool:
        return residue.id[0].startswith("H_") and residue.resname.strip() not in keep_names

    hetero = Counter(r.resname.strip() for r in structure.get_residues() if is_dropped(r))
    if not hetero:
        return text, None

    class NoHetero(Select):
        def accept_residue(self, residue):
            return not is_dropped(residue)

    return _write(structure, NoHetero()), f"removed {_counted(hetero)}"


# complete_backbone. Each atom's offset from its CA is a fixed mix of the vectors to the neighbouring CAs and of their
# cross product, `offset = a·(CA[i-1]-CA[i]) + b·(CA[i+1]-CA[i]) + c·(p×q)/3.8²` with p, q the two CA-CA steps. The three numbers per
# atom were fitted (least squares) on 15 of 20 public high-resolution PDB entries and checked on the other 5: error 0.29 Å (N), 0.51 Å (C).
# O is not fitted: it lies in the peptide plane, away from the bisector of C→CA and C→N(next), at 1.231 Å: error about 1.4 Å.
_NC_FIT = {"N": (0.3654, -0.0151, -0.3188), "C": (-0.0375, 0.3633, 0.0675)}
_CA_STEP = 4.5   # CA-CA distance above which the chain is broken (a real one is 3.8 Å)


def _unit(vector):
    return vector / np.linalg.norm(vector)


def _built_atoms(ca: np.ndarray) -> list[dict[str, np.ndarray]]:
    """N, C and O for each residue of one unbroken CA trace (see the fit above); the ends reflect the missing neighbour."""
    n = len(ca)
    before = lambda i: ca[i - 1] if i > 0 else 2 * ca[0] - ca[1]
    after = lambda i: ca[i + 1] if i < n - 1 else 2 * ca[-1] - ca[-2]
    atoms = []
    for i in range(n):
        back, ahead = before(i) - ca[i], after(i) - ca[i]
        cross = np.cross(ca[i] - before(i), after(i) - ca[i]) / 3.8**2
        atoms.append({name: ca[i] + a * back + b * ahead + c * cross for name, (a, b, c) in _NC_FIT.items()})
    for i, residue in enumerate(atoms):
        n_next = atoms[i + 1]["N"] if i < n - 1 else residue["C"] + 1.33 * _unit(residue["C"] - ca[i])
        residue["O"] = residue["C"] + 1.231 * _unit(-(_unit(ca[i] - residue["C"]) + _unit(n_next - residue["C"])))
    return atoms


@step("complete_backbone", kind="structure")
def complete_backbone(text: str) -> tuple[str, str | None]:
    """Build the missing N, C and O of a C-alpha-only chain (Proteina output) from its CA trace: approximate, about 0.3 / 0.5 / 1.4 Å off.

    A chain that already has its backbone atoms is left as it is. A residue's neighbours are the CAs 3.8 Å away: a longer gap starts a
    new segment, so it is never bridged. The residues keep their names; only atoms are added."""
    structure = _parse(text)
    built = 0
    for chain in structure[0]:
        residues = [r for r in chain if "CA" in r and not {"N", "C", "O"} <= set(a.get_id() for a in r)]
        if not residues:
            continue
        ca = np.array([r["CA"].coord for r in residues])
        cuts = [0, *(np.where(np.linalg.norm(ca[1:] - ca[:-1], axis=1) > _CA_STEP)[0] + 1), len(ca)]
        for start, stop in zip(cuts, cuts[1:]):
            for residue, atoms in zip(residues[start:stop], _built_atoms(ca[start:stop])):
                for name, coord in atoms.items():
                    if name not in residue:
                        residue.add(Atom(name, coord.astype("float32"), 1.0, 1.0, " ", f" {name:<3}", None, name[0]))
                        built += 1
    if not built:
        return text, None
    return _write(structure, Select()), f"built {built} backbone atoms (N, C, O) from the C-alpha trace (approximate)"
