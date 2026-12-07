"""protops-catalog HTTP API.

The DB sessions (the app's, and the SQL console's own), the
outbound HTTP client and the storage backend are FastAPI dependencies,
so tests swap them via `app.dependency_overrides`.
Everything is built lazily on first request: importing the app never
needs DATABASE_URL or storage config.
"""

import logging
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict
from functools import lru_cache
from typing import TypeVar

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from protops_catalog.formats import InvalidFileError, SequenceFormat, UnknownFormatError, get_format
from protops_catalog.formats.delimited import DELIMITERS, MEDIA_TYPES, write_delimited
from protops_catalog import importing
from protops_catalog.query import (
    MAX_PAGE_SIZE,
    FilterRejectedError,
    QueryRejectedError,
    QueryResult,
    SortRejectedError,
    TableNotFoundError,
    column_values,
    list_tables,
    parse_filters,
    parse_sort,
    run_query,
    table_all_rows,
    table_rows,
)
from protops_catalog.sources import (
    AccessionNotFoundError,
    SourceUnavailableError,
    UnknownSourceError,
    get_source,
    get_structure_source,
)
from protops_catalog.store import STRUCTURE_CONTENT_TYPES, STRUCTURE_PARSERS, put_structure
from protops_catalog.structure import StructureRecord
from protops_config.config import DatabaseConfig
from protops_core.sequence import SequenceRecord
from protops_db import kinds
from protops_db.database import make_engine, make_session_factory
from protops_db.handles import format_handle
from protops_db.models import SequenceRow, Structure
from protops_db.runs import get_input_item
from protops_storage import StorageBackend, StorageObjectNotFoundError, get_storage

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
T = TypeVar("T")


@lru_cache(maxsize=1)
def _session_factory() -> sessionmaker[Session]:
    return make_session_factory(make_engine())


def get_session_factory() -> sessionmaker[Session]:
    """The app's session factory, as a dependency (tests replace it). The runner routes open their own sessions."""
    return _session_factory()


def get_session() -> Iterator[Session]:
    with _session_factory()() as session:
        yield session


@lru_cache(maxsize=1)
def _console_session_factory() -> sessionmaker[Session] | None:
    url = DatabaseConfig.from_env().console_url
    if url is None:
        logger.warning("CONSOLE_DATABASE_URL is not set: the SQL console runs on the app's own DB login")
        return None
    return make_session_factory(make_engine(url))


def get_console_session(session: Session = Depends(get_session)) -> Iterator[Session]:
    """The SQL console's session: its least-privilege login, or the app's own as a fallback."""
    factory = _console_session_factory()
    if factory is None:
        yield session
        return
    with factory() as console_session:
        yield console_session


def get_http_client() -> Iterator[httpx.Client]:
    with httpx.Client(timeout=10.0, follow_redirects=True) as client:
        yield client


def get_storage_backend() -> StorageBackend:
    return get_storage()


def _fetch(source: str, accession: str, client: httpx.Client, get=get_source) -> SequenceRecord | StructureRecord:
    """Fetch through the `get` registry (sequence or structure sources), mapping errors to HTTP."""
    try:
        return get(source, client).fetch(accession)
    except UnknownSourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AccessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SourceUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _format(name: str) -> SequenceFormat:
    try:
        return get_format(name)
    except UnknownFormatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _check_mode(source: str | None, format_name: str | None) -> None:
    if (source is None) == (format_name is None):
        raise HTTPException(
            status_code=400, detail="give exactly one of ?source= (fetch) or ?format= (file upload)"
        )


def _read_upload(file: UploadFile | None) -> str:
    if file is None:
        raise HTTPException(status_code=422, detail="?format= needs a multipart `file` upload")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"upload exceeds {MAX_UPLOAD_BYTES} bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="upload is not UTF-8 text") from exc


@router.post("/sequences/import", status_code=201)
def import_sequence(
    source: str | None = None,
    accession: str | None = None,
    format_name: str | None = Query(None, alias="format"),
    file: UploadFile | None = File(None),
    session: Session = Depends(get_session),
    client: httpx.Client = Depends(get_http_client),
) -> dict:
    """Store reference sequences, either fetched or uploaded.

    - `?source=uniprot&accession=...`: fetch one entry, returns its record;
      409 if that accession is already imported.
    - `?format=fasta|genbank|csv` + multipart `file`: parse every record in
      the file, returns `{"items": [records, each with its "hid" (SEQ-n)]}`.
      A nucleotide GenBank record is 422 (`protops_catalog.importing`).
    """
    _check_mode(source, format_name)
    if source is not None:
        if accession is None:
            raise HTTPException(status_code=422, detail="?source= needs ?accession=")
        record = _fetch(source, accession, client)

        # Checked on the fetched (canonical) accession, so a merged/secondary
        # accession of an already-imported entry is caught too.
        canonical = record.annotations.get("accession", accession)
        exists = select(SequenceRow.id).where(
            SequenceRow.source == record.source,
            SequenceRow.annotations["accession"].as_string() == canonical,
        )
        if session.scalar(exists) is not None:
            raise HTTPException(
                status_code=409, detail=f"{record.source} accession {canonical!r} is already imported"
            )

        row = SequenceRow.from_record(record)
        session.add(row)
        session.commit()
        return asdict(row.to_record())

    _format(format_name)  # 400 for an unknown format
    try:
        rows = importing.import_sequences(session, _read_upload(file), format_name)
    except InvalidFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    return {"items": [{"hid": format_handle(row), **asdict(row.to_record())} for row in rows]}


@router.get("/sequences/{sequence_id}/export")
def export_sequence(
    sequence_id: uuid.UUID,
    format_name: str = Query(alias="format"),
    session: Session = Depends(get_session),
) -> Response:
    """Download one sequence as `format` (fasta|genbank)."""
    fmt = _format(format_name)
    row = session.get(SequenceRow, sequence_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no sequence {sequence_id}")
    return Response(
        content=fmt.write([row.to_record()]),
        media_type=fmt.media_type,
        headers={"Content-Disposition": f'attachment; filename="{sequence_id}.{fmt.extension}"'},
    )


@router.get("/sequences/{sequence_id}")
def get_sequence(sequence_id: uuid.UUID, session: Session = Depends(get_session)) -> dict:
    """One sequence (as a `SequenceRecord`) plus its lineage and structures, for detail views.

    `parents` is everything the run item it came out of was given: the sequence
    it was derived from, the backbone it was designed for, or both. Empty when it was imported.
    """
    row = session.get(SequenceRow, sequence_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no sequence {sequence_id}")
    return {
        **asdict(row.to_record()),
        "run_id": str(row.run_id) if row.run_id else None,
        "parents": _parents(session, row),
        "structures": [{"id": str(s.id), "format": s.format} for s in row.structures],
    }


def _parents(session: Session, row: SequenceRow) -> list[dict]:
    """What `row`'s run item was given, as `{kind, id, hid}` — empty for an imported sequence."""
    if row.input_item_id is None:
        return []
    item = get_input_item(session, row.input_item_id)
    if item is None:
        return []
    hids = kinds.hids(session, item.refs)
    return [{"kind": kind, "id": str(ref_id), "hid": hids[ref_id]}
            for kind, ref_id in item.refs if ref_id in hids]


@router.get("/structures/{structure_id}")
def get_structure(
    structure_id: uuid.UUID,
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> dict:
    """The structure row plus metadata and chains parsed from its stored file (null if the file is gone)."""
    structure = _structure(session, structure_id)
    try:
        parsed = STRUCTURE_PARSERS[structure.format](storage.get(structure.storage_uri).decode())
    except (KeyError, StorageObjectNotFoundError, ValueError):
        parsed = None
    return {
        "id": str(structure.id),
        "sequence_id": str(structure.sequence_id) if structure.sequence_id else None,
        "run_id": str(structure.run_id) if structure.run_id else None,
        "format": structure.format,
        "storage_uri": structure.storage_uri,
        "metadata": parsed.metadata if parsed else None,
        "chains": [asdict(c) for c in parsed.chains] if parsed else None,
    }


@router.get("/structures/{structure_id}/export")
def export_structure(
    structure_id: uuid.UUID,
    format_name: str = Query("pdb", alias="format"),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> Response:
    """Download the stored structure file (v1: no format conversion)."""
    structure = _structure(session, structure_id)
    if format_name != structure.format:
        raise HTTPException(status_code=400, detail=f"structure is stored as {structure.format!r}; no conversion in v1")
    return structure_download(structure, storage, f"{structure_id}.{structure.format}")


def structure_download(structure: Structure, storage: StorageBackend, filename: str) -> Response:
    """The stored file of `structure` as a download named `filename` (404 when the file is gone from storage).
    Shared by the catalog's uuid route above and `GET /api/v1/structures/{STR-n}`."""
    try:
        content = storage.get(structure.storage_uri)
    except StorageObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="structure file missing from storage") from exc
    return Response(
        content=content,
        media_type=STRUCTURE_CONTENT_TYPES.get(structure.format, "application/octet-stream"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _structure(session: Session, structure_id: uuid.UUID) -> Structure:
    structure = session.get(Structure, structure_id)
    if structure is None:
        raise HTTPException(status_code=404, detail=f"no structure {structure_id}")
    return structure


@router.post("/structures/import", status_code=201)
def import_structure(
    source: str | None = None,
    accession: str | None = Query(None, alias="id"),
    format_name: str | None = Query(None, alias="format"),
    file: UploadFile | None = File(None),
    session: Session = Depends(get_session),
    client: httpx.Client = Depends(get_http_client),
    storage: StorageBackend = Depends(get_storage_backend),
) -> dict:
    """Store a structure (structure-first): file into protops-storage, a row into protops-db.

    - `?source=pdb&id=...`: fetch it.
    - `?format=pdb` + multipart `file`: upload it.

    The structure is stored on its own, with every chain in its file. No
    sequence is derived from it or linked to it (review): which
    sequence goes with a structure is the user's call.
    """
    _check_mode(source, format_name)
    if source is not None:
        if accession is None:
            raise HTTPException(status_code=422, detail="?source= needs ?id=")
        record = _fetch(source, accession, client, get=get_structure_source)
        structure = put_structure(session, storage, None, record.content, record.format)
    else:
        if format_name not in STRUCTURE_PARSERS:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown structure format {format_name!r}. Registered: {sorted(STRUCTURE_PARSERS)}",
            )
        try:
            structure, record = importing.import_structure(session, storage, _read_upload(file), format_name)
        except InvalidFileError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    importing.commit_or_discard(session, storage, structure)
    return {
        "structure_id": str(structure.id),
        "format": structure.format,
        "storage_uri": structure.storage_uri,
        "hid": format_handle(structure),
        "metadata": record.metadata,
        "chains": [asdict(c) for c in record.chains],
    }


@router.get("/tables")
def get_tables(session: Session = Depends(get_session)) -> dict:
    """Tables in the exposed schemas, with their column names."""
    return {"tables": list_tables(session)}


# `?filter=status:failed&filter=parent_hid`: exact match as text; no `:` means IS NULL.
FILTER_QUERY = Query([], alias="filter", description="<column>:<value> (exact) or <column> (IS NULL); repeatable, ANDed")
SORT_QUERY = Query(None, description="<column> (ascending) or -<column> (descending); default: primary-key order")
# Machine-id columns (uuids, handle, content_hash) are left out unless `ids=show`.
IDS_QUERY = Query("hide", pattern="^(hide|show)$", description="hide (default) or show the machine-id columns")


def _browse(read: Callable[[], T]) -> T:
    """Run a browse read, mapping its errors to HTTP: unknown table -> 404, bad filter or sort -> 400."""
    try:
        return read()
    except TableNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"no table {exc}") from exc
    except (FilterRejectedError, SortRejectedError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/tables/{schema}/{name}/rows")
def get_table_rows(
    schema: str,
    name: str,
    limit: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    filters: list[str] = FILTER_QUERY,
    sort: str | None = SORT_QUERY,
    ids: str = IDS_QUERY,
    session: Session = Depends(get_session),
) -> dict:
    """One page of a table (optionally filtered and sorted; default: primary-key order). `total` counts the
    filtered rows; `filterable` columns are also the sortable ones. Machine-id columns are left out unless
    `ids=show`; `hidden_columns` names them either way."""
    page, total, filterable, hidden = _browse(lambda: table_rows(
        session, schema, name, limit=limit, offset=offset, filters=parse_filters(filters), sort=parse_sort(sort),
        show_ids=ids == "show"))
    return {"columns": page.columns, "rows": page.rows, "total": total, "limit": limit, "offset": offset,
            "filterable": filterable, "sort": sort or None, "hidden_columns": hidden, "ids": ids}


@router.get("/tables/{schema}/{name}/columns/{column}/values")
def get_column_values(
    schema: str, name: str, column: str, filters: list[str] = FILTER_QUERY, session: Session = Depends(get_session),
) -> dict:
    """A column's distinct values for a filter dropdown, narrowed by the other filters (capped, `truncated`)."""
    values, truncated = _browse(lambda: column_values(session, schema, name, column, parse_filters(filters)))
    return {"values": values, "truncated": truncated}


class QueryRequest(BaseModel):
    sql: str


def _console(session: Session, sql: str) -> QueryResult:
    try:
        return run_query(session, sql)
    except QueryRejectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _delimited_response(result: QueryResult, ext: str, filename: str) -> Response:
    if ext not in DELIMITERS:
        raise HTTPException(status_code=404, detail=f"no export format {ext!r} (csv|tsv)")
    return Response(
        content=write_delimited(result.columns, result.rows, DELIMITERS[ext]),
        media_type=MEDIA_TYPES[ext],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}.{ext}"',
            "X-Truncated": str(result.truncated).lower(),
        },
    )


@router.post("/query")
def post_query(request: QueryRequest, session: Session = Depends(get_console_session)) -> dict:
    """Read-only SQL console: one SELECT/WITH statement, READ ONLY, timeout, row cap."""
    result = _console(session, request.sql)
    return {
        "columns": result.columns,
        "rows": result.rows,
        "row_count": len(result.rows),
        "truncated": result.truncated,
    }


@router.post("/query/export.{ext}")
def export_query(ext: str, request: QueryRequest, session: Session = Depends(get_console_session)) -> Response:
    """SQL console result as CSV/TSV (same guardrails and row cap; `X-Truncated` header)."""
    return _delimited_response(_console(session, request.sql), ext, "query")


@router.get("/tables/{schema}/{name}/export.{ext}")
def export_table(
    schema: str, name: str, ext: str, filters: list[str] = FILTER_QUERY, sort: str | None = SORT_QUERY,
    ids: str = IDS_QUERY, session: Session = Depends(get_session),
) -> Response:
    """A whole table (or its filtered rows) as CSV/TSV, in the same order as the page (`sort`, else primary key);
    machine-id columns only with `ids=show`."""
    result = _browse(lambda: table_all_rows(session, schema, name, parse_filters(filters), parse_sort(sort),
                                            show_ids=ids == "show"))
    return _delimited_response(result, ext, name)
