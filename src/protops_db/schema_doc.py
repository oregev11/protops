"""Render the DB schema (from the SQLAlchemy models) as the "DB tables" page, docs/db-tables.md.

The block between `<!-- schema:start -->` and `<!-- schema:end -->` is
generated, never hand-edited; `tests/protops_db/test_schema_doc.py` fails when it
is stale. Regenerate after changing `models.py`:

    PYTHONPATH=src pipenv run python -m protops_db.schema_doc
"""

from pathlib import Path

from sqlalchemy import Column, Table
from sqlalchemy.dialects import postgresql

from protops_db.models import Base

START = "<!-- schema:start -->"
END = "<!-- schema:end -->"
README = Path(__file__).resolve().parents[2] / "docs" / "db-tables.md"


def _notes(col: Column) -> str:
    notes = []
    if col.primary_key:
        notes.append("PK")
    notes += [f"FK → `{fk.target_fullname}`" for fk in col.foreign_keys]
    if col.identity is not None:
        notes.append("auto-numbered")
    if col.computed is not None:
        # `\|`: a bare pipe ends the table cell, even inside backticks (GFM)
        notes.append(f"generated: `{col.computed.sqltext}`".replace("|", "\\|"))
    if col.unique:
        notes.append("unique")
    return ", ".join(notes)


def _table(table: Table) -> str:
    rows = [
        f"| `{c.name}` | {c.type.compile(dialect=postgresql.dialect())} "
        f"| {'yes' if c.nullable else 'no'} | {_notes(c)} |"
        for c in table.columns
    ]
    return "\n".join(
        [f"### `{table.name}`", "", "| column | type | nullable | notes |", "|---|---|---|---|", *rows]
    )


def render() -> str:
    """The generated block, markers included."""
    body = "\n\n".join(_table(t) for t in Base.metadata.sorted_tables)
    return f"{START}\n{body}\n{END}"


def update_readme(path: Path = README) -> bool:
    """Rewrite the block in `path`; True if anything changed."""
    text = path.read_text()
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    new = head + render() + tail
    path.write_text(new)
    return new != text


if __name__ == "__main__":
    print("README DB tables:", "updated" if update_readme() else "already up to date")
