# Reference: the catalog HTTP API

**[protops](../../README.md)** › **[Docs](../README.md)** › The catalog HTTP API

### Catalog API

`protops-catalog` is served by the `serve` role next to
`/api/health`. All examples run against the [Quickstart](../../README.md#quickstart) stack.
Run endpoints (`/api/runs`) are not available yet; browse runs
in the table browser or the SQL console.

| Endpoint | Section |
|---|---|
| `POST /api/sequences/import?source=uniprot` | [Import a sequence by accession](#import-a-sequence-by-accession) |
| `POST /api/structures/import?source=pdb` · `?format=pdb` | [Import a structure](#import-a-structure-by-pdb-id-or-file) |
| `POST /api/sequences/import?format=…` · `GET /api/sequences/{id}/export` | [Sequence files](#upload--download-sequence-files) · [CSV](#csv-import-csvtsv-export) |
| `GET /api/sequences/{id}` · `GET /api/structures/{id}[/export]` | [Detail views](#detail-endpoints) |
| `GET /api/tables…` · `POST /api/query` | [Browse tables and query with SQL](#browse-tables-and-query-with-sql) |

#### Import a sequence by accession

```bash
# import a sequence from UniProt by its accession
curl -X POST "localhost:8000/api/sequences/import?source=uniprot&accession=P69905"
```

The catalog fetches the entry from UniProt itself and stores it as a
reference `SequenceRow`: `source="uniprot"`, `organism` from the entry,
and `annotations` = `accession`, `entry_name`, `protein_name`, `genes`,
`taxon_id`. The response is the stored row as a `SequenceRecord`
(`item_id` is the new row's id).

| Response | When |
|---|---|
| `201` + record | imported |
| `400` | unknown `source` |
| `404` | UniProt has no active entry for the accession (for a merged/secondary accession, the message names the accession to use) |
| `409` | that accession is already imported for this source |
| `422` | `source` or `accession` missing |
| `502` | UniProt unreachable or failing |

Each accession is imported at most once per source: a re-import is
rejected with `409`, checked against the accession UniProt returns, so a
merged/secondary alias of an imported entry is caught too.

```mermaid
flowchart LR
    %% INPUT
    Client["Client<br/>POST /api/sequences/import"]

    %% APPLICATION
    subgraph Catalog["protops-catalog"]
        API["import endpoint"]
        Registry["source registry<br/>get_source(name)"]
        UniProt["UniProtSource<br/>→ SequenceRecord"]
    end

    %% DATA
    DB[("protops-db<br/>sequences")]

    %% EXTERNAL
    UniProtAPI["rest.uniprot.org"]

    %% FLOW
    Client --> API
    API --> Registry
    Registry --> UniProt
    UniProt --> UniProtAPI
    API -- "SequenceRow.from_record" --> DB

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,Registry,UniProt app
    class DB data
    class UniProtAPI external
    class Client client
```

Sources are registered by name (`protops_catalog/sources/`), the same
pattern as `protops-storage`. There are two registries, one per kind:
sequence sources (`uniprot`) for `/api/sequences/import`, and structure
sources (`pdb`, below) for `/api/structures/import`. Each endpoint only
accepts its own kind, so `/api/sequences/import?source=pdb` is `400`.

#### Import a structure by PDB id or file

```bash
curl -X POST "localhost:8000/api/structures/import?source=pdb&id=4HHB"            # fetch from RCSB
curl -X POST "localhost:8000/api/structures/import?format=pdb" -F "file=@1crn.pdb"  # or upload a file
```

Exactly one of `?source=` / `?format=`; both create the same row. The
structure is the primary object: the catalog parses **every chain** plus
header metadata (`pdb_id`, `title`, `method`, `resolution`, `organism`),
writes the file to protops-storage (`structures/STR-<n>.pdb`, named by the
structure's handle, byte-identical), and creates a `Structure` row
(`format="pdb"`, `storage_uri` → the stored file) with **no linked
sequence** (`sequence_id` null).

A structure can have several chains, and which sequence goes with it is the
user's call, so protops never derives one. To run a model on sequences
against a structure, pass both to `run submit` (`--sequences` +
`--structures`, one value each). The run records the
pairing, and the structure row stays unlinked.

The response leads with the structure: `{structure_id, format,
storage_uri, metadata, chains: [{id, sequence, is_protein}]}`. Error
codes: `400` unknown structure source (e.g. `uniprot`), `404` unknown id
or no PDB-format file (very large entries are mmCIF-only), `422`
unparseable file, `502` RCSB down.

Needs storage config (`STORAGE_TARGET`, [Configuration](../development.md#configuration));
Compose points the containers at `./data/storage`, the same folder the CLI
uses, so a file written by either is readable by the other.

#### Upload / download sequence files

Same import endpoint, but `?format=` + a multipart `file` instead of
`?source=` (exactly one of the two). Also from the CLI (`protops sequences
import`) and the UI (**Tools → Import**, `http://localhost:8000/#/import`).

```bash
# import every record in a FASTA or GenBank file
curl -X POST "localhost:8000/api/sequences/import?format=fasta"   -F "file=@sequences.fasta"
# import a GenBank file
curl -X POST "localhost:8000/api/sequences/import?format=genbank" -F "file=@NP_000508.gp"

# export one sequence (id = item_id from the import response)
curl -OJ "localhost:8000/api/sequences/<id>/export?format=fasta"
# export one sequence as GenBank
curl -OJ "localhost:8000/api/sequences/<id>/export?format=genbank"
```

| Format | Import → `SequenceRow` | Export |
|---|---|---|
| `fasta` | `source="fasta"`; header's first word → `annotations.id`, rest → `annotations.description` | reproduces the header; rows from other sources use `accession`, else the row id |
| `genbank` | `source="genbank"`, `organism`; header fields + the whole feature table → `annotations` (`features`: `type`, `start`, `end`, `strand`, `qualifiers`) | full record incl. features; rows from other sources are written as `protein` |

| Response | When |
|---|---|
| `201` + `{"items": [records, each with its "hid" (SEQ-n)]}` | imported |
| `400` | bad mode/format |
| `413` | over 50 MB |
| `422` | missing file, not UTF-8, no parseable records, or a nucleotide (DNA/RNA) GenBank record: protops stores protein sequences, so download the protein (GenPept) record instead |
| export `404` / `400` | unknown id / unknown format |

v1 limits: GenBank compound (join) locations are stored as their outer
span; GenBank never creates STRUCTURE rows.

Formats are registered by name (`protops_catalog/formats/`), same
idiom as sources: CSV (below) is one more format file.

#### CSV import, CSV/TSV export

`csv` is a third upload/export format on the same endpoints:

```bash
# import a CSV of sequences
curl -X POST "localhost:8000/api/sequences/import?format=csv" -F "file=@sequences.csv"
# export one sequence as CSV
curl -OJ "localhost:8000/api/sequences/<id>/export?format=csv"
```

CSV import maps columns **by header name**: `sequence` (required),
`source` (empty → `"csv"`), `organism`; every other column goes into
`annotations` (empty cells dropped). A `sequences` table export
(below) imports back as-is: `id`/`handle`/`run_id`/`input_item_id` (and the joined `*_hid` columns) are ignored (new
reference rows are created) and the `annotations` column is read as a
JSON object.

Any exposed table, and any SQL console result, downloads as CSV or TSV:

```bash
# export the whole sequences table as CSV
curl -OJ localhost:8000/api/tables/public/sequences/export.csv
# or as TSV
curl -OJ localhost:8000/api/tables/public/sequences/export.tsv
# export the result of a SQL query
curl -X POST localhost:8000/api/query/export.csv -H 'Content-Type: application/json' \
  -d '{"sql": "SELECT source, organism FROM sequences"}' -o query.csv
```

TSV isn't a separate exporter: both go through
`formats/delimited.py:write_delimited` with a different delimiter.
`NULL` → empty cell, JSON values (`annotations`) → JSON text. Table
exports are the whole table in primary-key order; query exports keep
every console guardrail, including the row cap (`X-Truncated: true`
header when capped). Unknown extension or table → `404`.

#### Detail endpoints

The UI's detail views use three read endpoints:

| Endpoint | Returns |
|---|---|
| `GET /api/sequences/{id}` | the record + `run_id`, `parents` (what its run item was given, as `{kind, id, hid}`), `structures` |
| `GET /api/structures/{id}` | the row + `metadata`, `chains`, parsed from the stored file (`null` if the file is gone); `sequence_id` is `null` for an imported structure |
| `GET /api/structures/{id}/export?format=pdb` | the stored file; v1 has no format conversion, so another format is `400` |

#### Browse tables and query with SQL

```bash
# tables in the exposed schema (public), with columns
curl localhost:8000/api/tables

# one page of a table, ordered by primary key (limit 1-1000, default 50)
curl "localhost:8000/api/tables/public/sequences/rows?limit=20&offset=0"

# machine ids (every uuid column, handle, content_hash) are left out unless asked for; same on exports
curl "localhost:8000/api/tables/public/sequences/rows?ids=show"

# filter rows: exact match, repeatable (ANDed); a bare column means IS NULL
curl "localhost:8000/api/tables/public/runs/rows?filter=status:failed&filter=task:score"
# the scores of one run
curl "localhost:8000/api/tables/public/scores/rows?filter=run_hid:RUN-7"

# sort: <column> ascending, -<column> descending; by the column's own type (hid / *_hid
# by number: SEQ-9 before SEQ-10), nulls last, primary key as tiebreak; combines with filters.
# JSON/array columns can't be sorted (400)
curl "localhost:8000/api/tables/public/scores/rows?sort=-value&filter=run_hid:RUN-7"

# a column's distinct values, for a filter dropdown (capped at 200, narrowed by the other filters)
curl "localhost:8000/api/tables/public/runs/columns/status/values"

# export only the filtered rows, in the page's order
curl -OJ "localhost:8000/api/tables/public/runs/export.csv?filter=status:failed&sort=-created_at"

# read-only SQL console
curl -X POST localhost:8000/api/query -H 'Content-Type: application/json' \
  -d '{"sql": "SELECT source, count(*) FROM sequences GROUP BY source"}'
```

Rows come back as `{"columns": [...], "rows": [[...]], ...}`; browsing
adds `total`/`limit`/`offset`, the console adds `row_count`/`truncated`.

**Column order.** Browsing and table exports list the columns in display
order. Human ids come first: the row's `hid`, then a joined `<fk>_hid`
per foreign key, so a score shows `RUN-7`, `SEQ-142`. The useful columns
come next, and the long uuids (`id`, `*_id`) come last. The SQL console
keeps the order your `SELECT` asks for.

**Machine ids are hidden by default.** Every uuid column, plus `handle` (the
number behind `hid`) and `content_hash`, is left out of browse pages and
table exports unless you pass `ids=show` (the UI's **Show ids** button).
The response's `hidden_columns` names them either way, and filtering or
sorting on them still works (`filter=run_id:<uuid>`). The rule is one
function (`protops_catalog/columns.py:is_hidden_by_default`), so it covers
every table, including new ones; `tests/protops_catalog/test_hidden_ids.py`
enforces it across all exposed tables.

Only tables in `public` are exposed (not `alembic_version`); any other
name is `404`. Table names never reach SQL text unless they're on that
list.

**Console guardrails**, each enforced in
`protops_catalog/query.py`:

| Guardrail | Behaviour |
|---|---|
| Allowlist | exactly **one** statement, starting with `SELECT` or `WITH` (split with `sqlparse`, so `SELECT 1; COMMIT; DROP ...` is rejected) |
| `READ ONLY` transaction | Postgres rejects every write, including `WITH d AS (DELETE ...)` |
| Statement timeout | 5 s (`SET LOCAL statement_timeout`) |
| Row cap | 1000 rows; more → first 1000 + `"truncated": true` |
| Least-privilege login | runs as `protops_console` via `CONSOLE_DATABASE_URL`: `SELECT` on `public` only, so superuser calls like `pg_read_file`, `pg_terminate_backend` or `set_config('role', …)` → `400` |

A rejected or failing query is `400` with a one-line reason. The SQL is
run on the raw driver cursor with no parameters, so `:name` or `%` in
literals is passed through untouched.

The `protops_console` role and its grants come from a migration (roles
are server-wide, so it's created if missing and never dropped); its
password is config, applied by the `migrate` role from
`CONSOLE_DATABASE_URL`. Compose sets both for you. It's a separate
login rather than `SET ROLE`, because a superuser session can undo
`SET ROLE` from inside a `SELECT`.

---

