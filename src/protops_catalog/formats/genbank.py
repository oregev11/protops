"""GenBank import/export, via Biopython.

Feature-table entries map onto `annotations["features"]` (jsonb):
`{type, start, end, strand, qualifiers}`. v1 stores each feature's
outer span, so compound (join) locations export as one simple span.
GenBank never touches STRUCTURE: structural cross-references stay
plain qualifiers.
"""

import io

from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqFeature import SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord

from protops_catalog.formats.base import InvalidFileError
from protops_catalog.formats.registry import register_format
from protops_core.sequence import SequenceRecord

# Record-level GenBank header fields kept in annotations (JSON-safe ones only).
_HEADER_FIELDS = ("molecule_type", "topology", "data_file_division", "date", "accessions", "keywords", "taxonomy")


class GenBankFormat:
    media_type = "text/x-genbank"
    extension = "gb"

    def parse(self, text: str) -> list[SequenceRecord]:
        try:
            parsed = list(SeqIO.parse(io.StringIO(text), "genbank"))
        except ValueError as exc:
            raise InvalidFileError(f"invalid GenBank: {str(exc).splitlines()[0]}") from exc
        if not parsed:
            raise InvalidFileError("no GenBank records found")
        return [_from_seqrecord(r) for r in parsed]

    def write(self, records: list[SequenceRecord]) -> str:
        out = io.StringIO()
        SeqIO.write([_to_seqrecord(r) for r in records], out, "genbank")
        return out.getvalue()


def _from_seqrecord(r: SeqRecord) -> SequenceRecord:
    annotations = {
        "id": r.id,
        "name": r.name,
        "description": r.description,
        **{k: r.annotations[k] for k in _HEADER_FIELDS if k in r.annotations},
        "features": [
            {
                "type": f.type,
                "start": int(f.location.start),
                "end": int(f.location.end),
                "strand": f.location.strand,
                "qualifiers": {k: list(v) for k, v in f.qualifiers.items()},
            }
            for f in r.features
        ],
    }
    return SequenceRecord(
        item_id=None,
        sequence=str(r.seq),
        source="genbank",
        organism=r.annotations.get("organism"),
        annotations=annotations,
    )


def _to_seqrecord(record: SequenceRecord) -> SeqRecord:
    annotations = record.annotations or {}
    record_id = annotations.get("id") or annotations.get("accession") or record.item_id or "sequence"
    header = {k: annotations[k] for k in _HEADER_FIELDS if k in annotations}
    header.setdefault("molecule_type", "protein")
    if record.organism:
        header["organism"] = record.organism
    features = [
        SeqFeature(SimpleLocation(f["start"], f["end"], f.get("strand")), type=f["type"], qualifiers=f.get("qualifiers", {}))
        for f in annotations.get("features", [])
    ]
    return SeqRecord(
        Seq(record.sequence or ""),
        id=record_id,
        name=(annotations.get("name") or record_id)[:16],
        description=annotations.get("description", ""),
        annotations=header,
        features=features,
    )


register_format("genbank", GenBankFormat())
