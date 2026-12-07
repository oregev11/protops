"""The order the catalog shows a table's columns in.

People read a table left to right, so the catalog puts what they recognise
first and the long uuids last:

1. `hid`, the row's own human id (`SEQ-142`);
2. `<fk>_hid`: each uuid FK to a table with a `hid` gets that row's hid
   joined in (`run_id` -> `run_hid` = `RUN-7`), so tables with no hid of
   their own (`scores`, `run_input_parts`) still start with human ids. A
   polymorphic `(input_type, ref_id)` pair, which can't be a FK, gets
   `ref_hid` the same way, through the input-kind registry (`SEQ-5`,
   `STR-1`);
3. `LEAD_COLUMNS`, when the table has them, in that order;
4. every other column, in the table's own order;
5. `handle` (the number behind `hid`), then every uuid / uuid-array column.

Machine ids are hidden by default: every uuid column plus
`HIDDEN_BY_DEFAULT` (`handle`, the number behind `hid`; `content_hash`). The
API leaves them out unless asked (`ids=show`), and the UI's "show ids"
toggle brings them back. `is_hidden_by_default` is the one rule, applied to
every table, including ones added later.

This is a read-time order only. The DB's physical column order is untouched
(Postgres can't reorder columns without rebuilding the table), and the SQL
console returns whatever its `SELECT` asks for.

    >>> from sqlalchemy import MetaData, Table
    >>> scores = Table("scores", MetaData(), autoload_with=engine)
    >>> list(display_select(scores).selected_columns.keys())[:4]
    ['run_hid', 'sequence_hid', 'structure_hid', 'metric']
"""

from sqlalchemy import Column, Select, Table, and_, column, func, select
from sqlalchemy import table as table_clause
from sqlalchemy.dialects.postgresql import ARRAY, UUID

from protops_db import kinds

HID = "hid"
HANDLE = "handle"
# A ref to a row of any registered input kind: no FK is possible, so the kind column says
# which table `ref_id` points into (`run_input_parts`).
REF_TYPE, REF_ID, REF_HID = "input_type", "ref_id", "ref_hid"
# Not uuids, but just as unreadable: shown only with "show ids" / `ids=show`.
HIDDEN_BY_DEFAULT = (HANDLE, "content_hash")
LEAD_COLUMNS = (
    "task", "status", "model_name", "model_version", "metric", "value",
    "source", "organism", "format", "created_at", "started_at", "finished_at",
)


def _is_long_id(column: Column) -> bool:
    kind = column.type.item_type if isinstance(column.type, ARRAY) else column.type
    return isinstance(kind, UUID)


def _rank(column: Column) -> tuple[int, int]:
    """Sort key: (group, position in group). Python's sort is stable, so ties keep table order.

    Group 1, the joined `<fk>_hid` columns, isn't a column of `table`: `display_select` adds it after `hid`.
    """
    if column.name == HID:
        return (0, 0)
    if column.name in LEAD_COLUMNS:
        return (2, LEAD_COLUMNS.index(column.name))
    if column.name == HANDLE:
        return (4, 0)
    if _is_long_id(column):
        return (5, 0)
    return (3, 0)


def is_hidden_by_default(column: Column) -> bool:
    """True for a machine id nobody reads: any uuid / uuid-array column, or `HIDDEN_BY_DEFAULT`.

        >>> [c.name for c in display_select(scores).selected_columns if not is_hidden_by_default(c)]
        ['run_hid', 'sequence_hid', 'structure_hid', 'input_item_hid', 'metric', 'value']
    """
    return _is_long_id(column) or column.name in HIDDEN_BY_DEFAULT


def hid_name(fk_column: Column) -> str:
    """`run_id` -> `run_hid`, `sequence_id` -> `sequence_hid`."""
    return f"{fk_column.name.removesuffix('_id')}_{HID}"


def display_select(table: Table) -> Select:
    """`SELECT` every column of a reflected `table` in display order, with FK hids joined in.

    Each FK to a table with a `hid` adds a LEFT JOIN on its own alias, so two FKs to the
    same table (`scores.sequence_id` and `structures.sequence_id`) don't collide, a
    self-referential FK would work, and a null FK gives a null hid.
    """
    joined = []
    source = table
    for column in table.columns:
        for fk in column.foreign_keys:
            target = fk.column.table
            if HID not in target.columns:
                continue
            alias = target.alias(f"{hid_name(column)}_src")
            source = source.outerjoin(alias, column == alias.c[fk.column.name])
            joined.append(alias.c[HID].label(hid_name(column)))
    if REF_TYPE in table.columns and REF_ID in table.columns:
        source, ref_hid = _join_ref_hid(table, source)
        joined.append(ref_hid)
    own = sorted(table.columns, key=_rank)
    hid = [c for c in own if c.name == HID]
    rest = [c for c in own if c.name != HID]
    return select(*hid, *joined, *rest).select_from(source)


def _join_ref_hid(table: Table, source):
    """LEFT JOIN each registered kind's table on `(input_type, ref_id)` and coalesce their hids
    into `ref_hid`. Only the matching kind's join hits, and a dangling ref gives null."""
    hids = []
    for kind in kinds.kind_names():
        target_name = kinds.table_for(kind).__tablename__
        target = table_clause(target_name, column("id"), column(HID)).alias(f"{REF_HID}_{kind}_src")
        source = source.outerjoin(target, and_(table.c[REF_ID] == target.c.id, table.c[REF_TYPE] == kind))
        hids.append(target.c[HID])
    return source, func.coalesce(*hids).label(REF_HID)
