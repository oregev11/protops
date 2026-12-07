"""UniProt fetch-by-accession source.

Reads UniProtKB's REST JSON directly. It's a stable, documented shape,
so no Biopython parser is needed here.
"""

import re

import httpx

from protops_catalog.sources.base import AccessionNotFoundError, SourceUnavailableError
from protops_catalog.sources.registry import register_source
from protops_core.sequence import SequenceRecord

UNIPROT_ENTRY_URL = "https://rest.uniprot.org/uniprotkb/{accession}.json"
_ACCESSION_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class UniProtSource:
    def __init__(self, client: httpx.Client):
        self._client = client

    def fetch(self, accession: str) -> SequenceRecord:
        if not _ACCESSION_RE.match(accession):
            raise AccessionNotFoundError(f"invalid UniProt accession {accession!r}")

        try:
            response = self._client.get(UNIPROT_ENTRY_URL.format(accession=accession))
        except httpx.HTTPError as exc:
            raise SourceUnavailableError(f"UniProt request failed: {exc}") from exc

        # UniProt answers 400 for a malformed accession, 404 for an unknown one.
        if response.status_code in (400, 404):
            raise AccessionNotFoundError(f"UniProt has no entry {accession!r}")
        if response.status_code != 200:
            raise SourceUnavailableError(f"UniProt returned HTTP {response.status_code}")

        try:
            entry = response.json()
        except ValueError as exc:
            raise SourceUnavailableError("UniProt returned a non-JSON response") from exc

        sequence = entry.get("sequence", {}).get("value")
        if not sequence:  # inactive (merged/demerged/deleted) entries have no sequence
            raise AccessionNotFoundError(_inactive_message(accession, entry))

        return SequenceRecord(
            item_id=None,
            sequence=sequence,
            source="uniprot",
            organism=entry.get("organism", {}).get("scientificName"),
            annotations=_annotations(entry),
        )


def _inactive_message(accession: str, entry: dict) -> str:
    replacements = entry.get("inactiveReason", {}).get("mergeDemergeTo")
    if replacements:
        return f"UniProt entry {accession!r} is inactive; use {', '.join(replacements)} instead"
    return f"UniProt entry {accession!r} is inactive"


def _annotations(entry: dict) -> dict:
    description = entry.get("proteinDescription", {})
    name = description.get("recommendedName") or next(iter(description.get("submissionNames", [])), {})
    annotations = {
        "accession": entry.get("primaryAccession"),
        "entry_name": entry.get("uniProtkbId"),
        "protein_name": name.get("fullName", {}).get("value"),
        "genes": [g["geneName"]["value"] for g in entry.get("genes", []) if "geneName" in g] or None,
        "taxon_id": entry.get("organism", {}).get("taxonId"),
    }
    return {k: v for k, v in annotations.items() if v is not None}


register_source("uniprot", UniProtSource)
