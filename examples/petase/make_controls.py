"""Write the PETase wild type, its three published stabilised variants, two reported LESS stable ones and 19 single-point destabilizing mutations as one FASTA.

The wild type is read off the crystal structure (PDB 5XJH, chain A), so the controls have exactly
the residues ESM-IF sees and the literature's residue numbers apply unchanged.

Usage:   python examples/petase/make_controls.py data/petase/5XJH.pdb > data/petase/controls.fasta
Example: python examples/petase/make_controls.py data/petase/5XJH.pdb | head -2
         >wild_type 5XJH chain A, 263 aa
"""

import sys

THREE_TO_ONE = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H",
    "ILE": "I", "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P", "SER": "S", "THR": "T", "TRP": "W",
    "TYR": "Y", "VAL": "V",
}

# Mutations by the papers' numbering (= the PDB's numbering for 5XJH).
THERMO = ["S121E", "D186H", "R280A"]  # Son et al. 2019, ACS Catal 9:3519: Tm +8.8 °C
DURA = ["L117F", "Q119Y", "T140D", "W159H", "G165A", "I168R", "A180I", "S188Q", "S214H", "R280A"]  # Cui et al. 2021, ACS Catal: +31 °C
FAST = THERMO + ["R224Q", "N233K"]  # Lu et al. 2022, Nature 604:662: +22 °C
# Reported as LESS stable than their stabilised relatives. The papers' text gives no ΔTm against the wild type
# (per-mutant tables are in their supplements), so these are "worse than the improved parent", not proven worse than WT.
THERMO_N246D = THERMO + ["N246D"]  # Son et al. 2020: "significantly decreased activity and thermostability" vs ThermoPETase
GRAPE_TRIPLE = ["S214H", "D186H", "I168R"]  # Cui et al. 2021 (GRAPE): "stability dramatically decreased"; D186H clashes in the DuraPETase background
# Single-point DESTABILIZING mutations, from the supporting information of Cui et al. 2021, ACS Catal. 11:1340 (GRAPE),
# grouped by the reason the SI gives. Wild-type letters are checked against 5XJH like everything else.
DESTABILIZING = {
    "salt bridge broken": ["E44K", "R153V", "K252A", "K252L", "D263T", "D263H", "D263F", "D263Y", "R267D", "D283M"],
    "unsatisfied H-bond donor/acceptor": ["V84S", "F229Y", "G254T", "W257Y"],
    "proline/glycine inside a helix or sheet": ["A65G", "G79P", "S121P", "S122P", "A202G"],
}
VARIANTS = {"ThermoPETase": THERMO, "DuraPETase": DURA, "FAST-PETase": FAST,
            "ThermoPETase+N246D": THERMO_N246D, "GRAPE-S214H-D186H-I168R": GRAPE_TRIPLE}


def chain_a(pdb_path: str) -> dict[int, str]:
    """{residue number: one-letter code} of chain A, from its CA atoms."""
    with open(pdb_path) as pdb:
        return {int(line[22:26]): THREE_TO_ONE[line[17:20]]
                for line in pdb if line.startswith("ATOM") and line[12:16] == " CA " and line[21] == "A"}


def mutate(residues: dict[int, str], mutations: list[str]) -> str:
    """The sequence with each `S121E` applied; fails if the residue there is not the `S`."""
    changed = dict(residues)
    for mutation in mutations:
        old, number, new = mutation[0], int(mutation[1:-1]), mutation[-1]
        if changed.get(number) != old:
            raise SystemExit(f"{mutation}: residue {number} is {changed.get(number)}, not {old}")
        changed[number] = new
    return "".join(changed[number] for number in sorted(changed))


def main(pdb_path: str) -> None:
    residues = chain_a(pdb_path)
    wild_type = mutate(residues, [])
    print(f">wild_type 5XJH chain A, {len(wild_type)} aa\n{wild_type}")
    for name, mutations in VARIANTS.items():
        print(f">{name} {' '.join(mutations)}\n{mutate(residues, mutations)}")
    for reason, singles in DESTABILIZING.items():
        for mutation in singles:
            print(f">{mutation} destabilizing: {reason}\n{mutate(residues, [mutation])}")


if __name__ == "__main__":
    main(sys.argv[1])
