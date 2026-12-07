"""RCSB PDB fetch-by-accession structure source.

Downloads the entry's PDB-format file; parsing is shared with the PDB
file format (formats/pdb.py). Entries only published as mmCIF (very
large structures) have no .pdb file and come back as not found.
"""

import re

import httpx

from protops_catalog.formats.pdb import InvalidPdbError, parse_pdb
from protops_catalog.sources.base import AccessionNotFoundError, SourceUnavailableError
from protops_catalog.sources.registry import register_structure_source
from protops_catalog.structure import StructureRecord

RCSB_PDB_URL = "https://files.rcsb.org/download/{accession}.pdb"
_PDB_ID_RE = re.compile(r"^[0-9][A-Za-z0-9]{3}$")


class PdbSource:
    def __init__(self, client: httpx.Client):
        self._client = client

    def fetch(self, accession: str) -> StructureRecord:
        if not _PDB_ID_RE.match(accession):
            raise AccessionNotFoundError(f"invalid PDB id {accession!r}")

        try:
            response = self._client.get(RCSB_PDB_URL.format(accession=accession.upper()))
        except httpx.HTTPError as exc:
            raise SourceUnavailableError(f"RCSB PDB request failed: {exc}") from exc

        if response.status_code == 404:
            raise AccessionNotFoundError(f"RCSB PDB has no PDB-format entry {accession!r}")
        if response.status_code != 200:
            raise SourceUnavailableError(f"RCSB PDB returned HTTP {response.status_code}")

        try:
            return parse_pdb(response.text)
        except InvalidPdbError as exc:
            raise AccessionNotFoundError(f"PDB entry {accession!r}: {exc}") from exc


register_structure_source("pdb", PdbSource)
