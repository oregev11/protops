"""PDB file → `StructureRecord`.

Every chain from the SEQRES records, plus header metadata (pdb_id,
title, method, resolution, organism). No chain is turned into a catalog
sequence: the structure is stored on its own (review).
"""

import io

from Bio import SeqIO
from Bio.PDB.parse_pdb_header import parse_pdb_header

from protops_catalog.structure import Chain, StructureRecord


class InvalidPdbError(ValueError):
    """The content has no chains at all."""


def parse_pdb(text: str) -> StructureRecord:
    chains = [
        # nucleotides and unknown residues come out as X
        Chain(id=r.annotations["chain"], sequence=str(r.seq), is_protein=bool(str(r.seq).strip("X")))
        for r in SeqIO.parse(io.StringIO(text), "pdb-seqres")
    ]
    if not chains:
        raise InvalidPdbError("no chains (SEQRES records) found in PDB content")

    header = parse_pdb_header(io.StringIO(text))
    organism = next(
        (m.get("organism_scientific") for m in header.get("source", {}).values() if m.get("organism_scientific")),
        None,
    )
    metadata = {
        "pdb_id": header.get("idcode") or None,
        "title": header.get("name") or None,
        "method": header.get("structure_method") or None,
        "resolution": header.get("resolution"),
        "organism": organism.capitalize() if organism else None,
    }
    return StructureRecord(
        content=text,
        format="pdb",
        metadata={k: v for k, v in metadata.items() if v is not None},
        chains=chains,
    )
