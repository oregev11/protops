"""Catalog browse + read-only SQL console.

Console guardrails, all enforced here:
- exactly one statement, starting with SELECT or WITH (sqlparse-split,
  so `SELECT 1; COMMIT; DROP ...` can't escape the read-only transaction);
- `SET TRANSACTION READ ONLY`: Postgres itself rejects any write, including
  data-modifying CTEs;
- `SET LOCAL statement_timeout`;
- row cap: at most `ROW_CAP` rows come back, flagged `truncated`.

The read-only mode and timeout are transaction-local; the caller's
session ends the transaction (get_session closes it after the request).
"""

from dataclasses import dataclass

import sqlparse
from fastapi.encoders import jsonable_encoder
from sqlalchemy import ARRAY, JSON, MetaData, Select, Subquery, Table, Text, cast, func, inspect, select, text
from sqlalchemy.orm import Session

from protops_catalog.columns import display_select, is_hidden_by_default

EXPOSED_SCHEMAS = ("public",)
HIDDEN_TABLES = {"alembic_version"}
ROW_CAP = 1000
STATEMENT_TIMEOUT_MS = 5000
MAX_PAGE_SIZE = 1000
VALUES_CAP = 200


class TableNotFoundError(LookupError):
    """The table isn't one of the exposed tables."""


class QueryRejectedError(ValueError):
    """The SQL fails a console guardrail or errors in Postgres."""


class FilterRejectedError(ValueError):
    """A browse filter names a column that doesn't exist or can't be filtered."""


class SortRejectedError(ValueError):
    """A browse sort names a column that doesn't exist or can't be sorted."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list]
    truncated: bool = False


def list_tables(session: Session) -> list[dict]:
    """Exposed tables, each with every column in display order (`protops_catalog.columns`) and the ones
    hidden by default (machine ids)."""
    inspector = inspect(session.connection())
    tables = []
    for schema in EXPOSED_SCHEMAS:
        for name in sorted(inspector.get_table_names(schema=schema)):
            if name in HIDDEN_TABLES:
                continue
            columns = display_select(_table(session, schema, name)).selected_columns
            tables.append({"schema": schema, "name": name, "columns": list(columns.keys()),
                           "hidden_by_default": [c.name for c in columns if is_hidden_by_default(c)]})
    return tables


def hidden_columns(view: Subquery) -> list[str]:
    """The view's columns hidden by default: machine ids (uuids, `handle`, `content_hash`)."""
    return [c.name for c in view.c if is_hidden_by_default(c)]


def _shown(query: Select, view: Subquery, show_ids: bool) -> Select:
    """`query` with the hidden-by-default columns left out of the SELECT, unless `show_ids`. Filters and
    sort still use every column of the view, so `filter=run_id:<uuid>` works either way."""
    if show_ids:
        return query
    return query.with_only_columns(*(c for c in view.c if not is_hidden_by_default(c)))


def _table(session: Session, schema: str, name: str) -> Table:
    # Identifiers can't be bound parameters, so only reflect names that
    # are on the exposed list: user input never reaches the SQL text.
    if schema not in EXPOSED_SCHEMAS or name in HIDDEN_TABLES:
        raise TableNotFoundError(f"{schema}.{name}")
    if name not in inspect(session.connection()).get_table_names(schema=schema):
        raise TableNotFoundError(f"{schema}.{name}")
    return Table(name, MetaData(), schema=schema, autoload_with=session.connection())


# A browse filter: column -> exact value as text, or None for IS NULL.
Filters = dict[str, str | None]


def parse_filters(raw: list[str]) -> Filters:
    """`["status:failed", "parent_hid"]` -> `{"status": "failed", "parent_hid": None}` (no `:` means IS NULL).

    Only the first `:` splits, so values may contain colons (`created_at:2026-10-04 12:00:00+00`).
    """
    filters: Filters = {}
    for item in raw:
        column, sep, value = item.partition(":")
        if not column:
            raise FilterRejectedError(f"filter {item!r} has no column; use <column>:<value>")
        filters[column] = value if sep else None
    return filters


# A browse sort: (column, descending), or None for primary-key order.
Sort = tuple[str, bool] | None


def parse_sort(raw: str | None) -> Sort:
    """`"value"` -> `("value", False)`, `"-value"` -> `("value", True)`, empty/None -> `None` (key order)."""
    if not raw:
        return None
    descending = raw.startswith("-")
    column = raw[1:] if descending else raw
    if not column:
        raise SortRejectedError("sort needs a column: <column> (ascending) or -<column> (descending)")
    return column, descending


def filterable_columns(view: Subquery) -> list[str]:
    """Columns a filter can use: everything but JSON and array columns, which have no single value to pick."""
    return [c.name for c in view.c if not isinstance(c.type, (JSON, ARRAY))]


def _check_filterable(view: Subquery, column: str) -> None:
    allowed = filterable_columns(view)
    if column not in allowed:
        reason = "can't be filtered (JSON/array)" if column in view.c else "doesn't exist"
        raise FilterRejectedError(f"column {column!r} {reason}; filterable: {', '.join(allowed)}")


def _filtered(table: Table, filters: Filters) -> tuple[Select, Subquery]:
    """`SELECT * FROM (<display select>) WHERE <filters>`, plus that subquery (to order by / pick columns from)."""
    view = display_select(table).subquery()
    query = select(view)
    for column, value in filters.items():
        _check_filterable(view, column)
        # Deliberately compared as text: one form for every type, and a dropdown value round-trips
        # exactly. The cost is no index use (even on `id`/`hid`); fine at catalog sizes.
        query = query.where(view.c[column].is_(None) if value is None else cast(view.c[column], Text) == value)
    return query, view


def _order_keys(view: Subquery, column: str) -> list:
    """What ordering by `column` means: the column itself, except human ids (`hid`, `<fk>_hid`), which are
    text (`SEQ-10`) and would put `SEQ-10` before `SEQ-9`. They share one prefix per column, so length
    first, then text, is their numeric order."""
    col = view.c[column]
    return [func.length(col), col] if column == "hid" or column.endswith("_hid") else [col]


def _ordered(query: Select, table: Table, view: Subquery, sort: Sort = None) -> Select:
    """Order by `sort`'s column in its own type (numbers numerically, not as text), nulls last, then by the
    primary key so ties keep a stable order across pages. No sort: primary-key order."""
    key = [view.c[c.name] for c in (list(table.primary_key.columns) or list(table.columns))]
    if sort is None:
        return query.order_by(*key)
    column, descending = sort
    sortable = filterable_columns(view)  # JSON has no ordering in Postgres; arrays have no useful one
    if column not in sortable:
        reason = "can't be sorted (JSON/array)" if column in view.c else "doesn't exist"
        raise SortRejectedError(f"column {column!r} {reason}; sortable: {', '.join(sortable)}")
    targets = [k.desc() if descending else k.asc() for k in _order_keys(view, column)]
    return query.order_by(*(k.nulls_last() for k in targets), *key)


def table_rows(
    session: Session, schema: str, name: str, *, limit: int, offset: int, filters: Filters | None = None,
    sort: Sort = None, show_ids: bool = False,
) -> tuple[QueryResult, int, list[str], list[str]]:
    """One page of `schema.name` in display order, rows by `sort` (default: primary key), without the
    machine-id columns unless `show_ids`.

    Also returns the filtered row count, the filterable (= sortable) columns, and the columns hidden by
    default (whether or not this page shows them).
    """
    table = _table(session, schema, name)
    query, view = _filtered(table, filters or {})
    total = session.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    result = session.execute(_shown(_ordered(query, table, view, sort), view, show_ids).limit(limit).offset(offset))
    page = QueryResult(list(result.keys()), jsonable_encoder([list(r) for r in result]))
    return page, total, filterable_columns(view), hidden_columns(view)


def table_all_rows(
    session: Session, schema: str, name: str, filters: Filters | None = None, sort: Sort = None,
    show_ids: bool = False,
) -> QueryResult:
    """Every (filtered) row of `schema.name` in display order, rows by `sort` (default: primary key; exports),
    without the machine-id columns unless `show_ids`."""
    table = _table(session, schema, name)
    query, view = _filtered(table, filters or {})
    result = session.execute(_shown(_ordered(query, table, view, sort), view, show_ids))
    return QueryResult(list(result.keys()), jsonable_encoder([list(r) for r in result]))


def column_values(
    session: Session, schema: str, name: str, column: str, filters: Filters | None = None,
) -> tuple[list[str | None], bool]:
    """Distinct values of one column, as text, in the column's own order, for a filter dropdown.

    The other filters apply (so dropdowns narrow each other); the column's own doesn't.
    At most `VALUES_CAP` come back; the flag says whether there were more.

        >>> column_values(session, "public", "runs", "status")
        (['failed', 'succeeded'], False)
    """
    table = _table(session, schema, name)
    query, view = _filtered(table, {k: v for k, v in (filters or {}).items() if k != column})
    _check_filterable(view, column)
    target = view.c[column]
    distinct = (query.with_only_columns(cast(target, Text)).group_by(target)
                .order_by(*_order_keys(view, column)).limit(VALUES_CAP + 1))  # same order as a sort
    values = list(session.execute(distinct).scalars())
    return values[:VALUES_CAP], len(values) > VALUES_CAP


def check_sql(sql: str) -> str:
    """Return the single allowed statement, or raise `QueryRejectedError`."""
    statements = [s for s in sqlparse.parse(sql) if s.value.strip().strip(";").strip()]
    if len(statements) != 1:
        raise QueryRejectedError(f"exactly one statement allowed, got {len(statements)}")
    first = statements[0].token_first(skip_cm=True, skip_ws=True)
    if first is None or first.normalized not in ("SELECT", "WITH"):
        raise QueryRejectedError("only SELECT or WITH statements are allowed")
    return statements[0].value.strip().rstrip(";")


def run_query(session: Session, sql: str) -> QueryResult:
    statement = check_sql(sql)
    connection = session.connection()
    connection.execute(text("SET TRANSACTION READ ONLY"))
    connection.execute(text(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}"))
    # Raw DB-API cursor, no parameters: the user's text is never parsed
    # for `:name` binds (SQLAlchemy) or `%s` placeholders (psycopg2).
    cursor = connection.connection.cursor()
    try:
        cursor.execute(statement)
        columns = [c[0] for c in cursor.description or []]
        rows = cursor.fetchmany(ROW_CAP + 1) if cursor.description else []
    except connection.dialect.loaded_dbapi.Error as exc:
        raise QueryRejectedError(str(exc).strip().splitlines()[0]) from exc
    finally:
        cursor.close()
    return QueryResult(columns, jsonable_encoder([list(r) for r in rows[:ROW_CAP]]), truncated=len(rows) > ROW_CAP)
