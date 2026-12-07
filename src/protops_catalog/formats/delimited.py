"""Delimited-text import/export: CSV, and TSV via the same code path.

- `write_delimited`: the one generic writer behind every `export.csv` /
  `export.tsv` (any table, any SQL console result). TSV is just
  `delimiter="\\t"`, not a separate exporter.
- `CsvFormat`: the sequence file format registered as "csv". Import
  maps columns by header name: `sequence` (required), `source`,
  `organism`; any other column is folded into `annotations`. A
  `sequences` table export imports as-is: the server-owned `id`,
  `handle`, `hid`, `run_id`, `input_item_id` (and the joined `run_hid`,
  `input_item_hid`) are ignored and an `annotations` column is read as a JSON object.
"""

import csv
import io
import json

from protops_catalog.formats.base import InvalidFileError
from protops_catalog.formats.registry import register_format
from protops_core.sequence import SequenceRecord

DELIMITERS = {"csv": ",", "tsv": "\t"}
MEDIA_TYPES = {"csv": "text/csv", "tsv": "text/tab-separated-values"}
# Flat SequenceRecord fields a CSV column maps to by header name.
CSV_COLUMNS = ("sequence", "source", "organism")
# `sequences` table columns an import never takes from the file.
# parent_id/parent_hid were dropped; kept so a sequences.csv exported before then still
# re-imports cleanly instead of landing in `annotations`.
SERVER_COLUMNS = ("id", "handle", "hid", "parent_id", "run_id", "input_item_id",
                  "parent_hid", "run_hid", "input_item_hid")


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def write_delimited(columns: list[str], rows: list[list], delimiter: str = ",") -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([_cell(v) for v in row] for row in rows)
    return out.getvalue()


class CsvFormat:
    media_type = MEDIA_TYPES["csv"]
    extension = "csv"

    def parse(self, text: str) -> list[SequenceRecord]:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or "sequence" not in reader.fieldnames:
            raise InvalidFileError("CSV needs a header row with a `sequence` column")
        records = []
        for line, row in enumerate(reader, start=2):
            if None in row:
                raise InvalidFileError(f"line {line}: more cells than header columns")
            known = {c: row.pop(c, None) or None for c in CSV_COLUMNS}
            known["sequence"] = (known["sequence"] or "").strip()
            if not known["sequence"]:
                raise InvalidFileError(f"line {line}: empty `sequence`")
            known["source"] = known["source"] or "csv"
            annotations = _annotations_cell(row.pop("annotations", None), line)
            annotations.update({k: v for k, v in row.items() if k not in SERVER_COLUMNS and v not in (None, "")})
            records.append(SequenceRecord(item_id=None, annotations=annotations or None, **known))
        if not records:
            raise InvalidFileError("no CSV rows found")
        return records

    def write(self, records: list[SequenceRecord]) -> str:
        extra = sorted({k for r in records for k in (r.annotations or {})})
        columns = [*CSV_COLUMNS, *extra]
        rows = [
            [*(getattr(r, c) for c in CSV_COLUMNS), *((r.annotations or {}).get(k) for k in extra)] for r in records
        ]
        return write_delimited(columns, rows)


def _annotations_cell(value: str | None, line: int) -> dict:
    """An `annotations` cell as written by the table export: a JSON object, or empty."""
    if not value:
        return {}
    try:
        annotations = json.loads(value)
    except json.JSONDecodeError as exc:
        raise InvalidFileError(f"line {line}: `annotations` is not valid JSON") from exc
    if not isinstance(annotations, dict):
        raise InvalidFileError(f"line {line}: `annotations` must be a JSON object")
    return annotations


register_format("csv", CsvFormat())
