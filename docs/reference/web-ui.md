# Reference: the catalog web UI

**[protops](../../README.md)** › **[Docs](../README.md)** › The catalog web UI

### Catalog web UI

One-liner: bring the stack up and open the catalog in a browser:

```bash
# one command: build, start, create the tables, open the web UI
docker compose up -d --build && docker compose run --rm --build migrate && xdg-open http://localhost:8000/
```

The `serve` role serves a plain HTML/JS page (no build step,
`src/protops_app/static/`) at `/`, next to `/api`:

| View | Route | Shows |
|---|---|---|
| Workloads | `#/` | the landing page, top to bottom: **Needs attention** (stuck or failed runs and the command that fixes each), **Runs**, **Cloud spend** (when there is any), **Hosts & GPUs**, **Runners**; each box opens with a one-sentence description. The side menu lists Workloads, then Tools (Import, SQL console), then Tables |
| Table browser | `#/tables/public/<table>` | 50-row pages in primary-key order, prev/next, CSV/TSV export; ids link to detail views; a dropdown filter per column; click a header to sort by it, ▲ → ▼ → off; machine ids (uuids, `handle`, `content_hash`) hidden until **Show ids** |
| Sequence | `#/sequences/<id>` | source, organism, lineage (parent), residues in blocks of 10, annotations, GenBank feature table, linked structures, FASTA/GenBank/CSV download |
| Run | `#/runs/RUN-n` | the run's status text, logs, result downloads, and a **Structures** section: one row per structure file the run made so far (handle, format, input sequence) with a `download` link to `GET /api/v1/structures/STR-n` (saved as `STR-n.pdb\|cif`) and a **view 3D** button: one viewer panel under the list, cartoon coloured by chain, for pdb and cif (a C-alpha-only file is drawn as a trace, see below); a file over 5 MB or one that does not parse says so instead of drawing. Refreshes with the page; empty runs say so |
| Structure | `#/structures/<id>` | header metadata (title, method, resolution, organism), linked sequence (only when paired with one), chains table, 3D cartoon (3Dmol.js; a C-alpha trace for C-alpha-only files), PDB download |
| Import | `#/import` | upload sequences (FASTA / GenBank / CSV; format guessed from the file name) or a structure (PDB). Lists the new `SEQ-n` / `STR-n`, linked to their pages; the `STR-n` is usable as `--structures` in a CLI run |
| SQL console | `#/query` | read-only console (same guardrails), results table, CSV/TSV export; Ctrl+Enter runs |

**Filters.** Each table page has a filter row under the header, with one
dropdown per column. Pick a value to narrow the rows; filters combine and stay
in the URL. A column with more than 200 values turns into a type-to-search
box. JSON and array columns have no filter.

Everything comes from the [API](catalog-api.md#catalog-api). Values are inserted as text nodes,
never parsed as HTML, so imported annotations can't inject markup or
script. **C-alpha-only structures:** Proteina designs hold only CA atoms, so there is no backbone for a cartoon. `static/structure_view.js` detects them (every atom is a CA, no setting) and draws spheres joined by cylinders, coloured like the cartoon of the same page (rainbow along the chain on the catalog page, one colour per chain on the run page). Files with N/C/O atoms keep the cartoon. 3Dmol.js 2.5.5 is vendored in `static/vendor/` (BSD-3-Clause, licence beside it), so the hub needs no internet. If the library fails to load, the catalog's structure view falls back to
showing the PDB text.

