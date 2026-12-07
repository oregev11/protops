"""FASTA import/export, via Biopython.

The header's first word is kept as `annotations["id"]`, the rest as
`annotations["description"]`, so an exported file reproduces the
original header line.
"""

import io

from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqRecord import SeqRecord

from protops_catalog.formats.base import InvalidFileError
from protops_catalog.formats.registry import register_format
from protops_core.sequence import SequenceRecord


class FastaFormat:
    media_type = "text/x-fasta"
    extension = "fasta"

    def parse(self, text: str) -> list[SequenceRecord]:
        try:
            parsed = list(SeqIO.parse(io.StringIO(text), "fasta"))
        except ValueError as exc:
            raise InvalidFileError(f"invalid FASTA: {str(exc).splitlines()[0]}") from exc
        records = [
            SequenceRecord(
                item_id=None,
                sequence=str(r.seq),
                source="fasta",
                annotations=_header(r),
            )
            for r in parsed
            if len(r.seq)
        ]
        if not records:
            raise InvalidFileError("no FASTA records found")
        return records

    def write(self, records: list[SequenceRecord]) -> str:
        out = io.StringIO()
        SeqIO.write([_to_seqrecord(r) for r in records], out, "fasta")
        return out.getvalue()


def _header(r: SeqRecord) -> dict:
    description = r.description[len(r.id):].strip() if r.description.startswith(r.id) else r.description
    return {"id": r.id, "description": description} if description else {"id": r.id}


def _to_seqrecord(record: SequenceRecord) -> SeqRecord:
    annotations = record.annotations or {}
    record_id = annotations.get("id") or annotations.get("accession") or record.item_id or "sequence"
    return SeqRecord(Seq(record.sequence or ""), id=record_id, description=annotations.get("description", ""))


register_format("fasta", FastaFormat())
