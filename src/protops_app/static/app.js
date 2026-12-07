// protops dashboard web UI (merged with the workloads page): vanilla JS, hash routes, talks only to /api.
// `#/` is the live Workloads page (workloads.js); the catalog lives under `#/tables`, `#/sequences`, `#/query`, `#/import`.
// Every value from the API is inserted as text nodes, never parsed as HTML: imported
// annotations are untrusted input.

const view = document.getElementById("view");
const PAGE_SIZE = 50;
const DETAIL_TABLES = { sequences: "sequences", structures: "structures" };
const FK_LINKS = { sequence_id: "sequences", structure_id: "structures" };
// run_input_parts.ref_id has no FK: its table depends on the row's `input_type`.
const REF_LINKS = { sequence: "sequences", structure: "structures" };

// ---------- helpers ----------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined) node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, options);
  const body = response.headers.get("content-type")?.includes("json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(body?.detail ?? `HTTP ${response.status}`);
  return body;
}

function render(...nodes) {
  view.replaceChildren(...nodes.filter((n) => n !== null && n !== undefined));
  view.focus();
}

function showError(error) {
  render(el("h1", {}, "Something went wrong"), el("p", { class: "error" }, error.message));
}

function cellText(value) {
  if (value === null) return "null";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function truncate(text, max = 60) {
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

// A human id links to the row it names: `hid` via the row's own `id`, `<x>_hid` via its `<x>_id`.
function hidLink(column, row, table) {
  if (column === "hid") return DETAIL_TABLES[table] && [DETAIL_TABLES[table], row.id];
  if (column === "ref_hid") return REF_LINKS[row.input_type] && [REF_LINKS[row.input_type], row.ref_id];
  const fk = column.endsWith("_hid") && `${column.slice(0, -4)}_id`;
  return fk && FK_LINKS[fk] && [FK_LINKS[fk], row[fk]];
}

function cell(column, value, table, row = {}) {
  if (value === null) return el("td", { class: "null" }, "null");
  const text = cellText(value);
  const hid = hidLink(column, row, table);
  if (hid && hid[1]) return el("td", {}, el("a", { href: `#/${hid[0]}/${hid[1]}` }, text));
  const target = column === "id" ? DETAIL_TABLES[table] : FK_LINKS[column];
  if (target) return el("td", { class: "mono" }, el("a", { href: `#/${target}/${value}` }, text.slice(0, 8)));
  const mono = column === "sequence" || typeof value === "object";
  return el("td", { class: mono ? "mono" : "", title: text }, truncate(text));
}

// `headerCell(column)` renders a header's content (the table page makes sortable ones buttons).
// `hidden` columns aren't rendered, but their values still back the links (a hid cell links via its uuid).
function resultTable(columns, rows, table, filterRow = null, headerCell = (c) => c, hidden = new Set()) {
  if (!rows.length && !filterRow) return el("p", { class: "muted" }, "No rows.");
  const shown = columns.map((c, i) => [c, i]).filter(([c]) => !hidden.has(c));
  return el("div", { class: "scroll" },
    el("table", {},
      el("thead", {}, el("tr", {}, shown.map(([c]) => el("th", {}, headerCell(c)))), filterRow),
      el("tbody", {}, rows.map((row) => {
        const byName = Object.fromEntries(columns.map((c, i) => [c, row[i]]));
        return el("tr", {}, shown.map(([c, i]) => cell(c, row[i], table, byName)));
      }))));
}

function download(blob, filename) {
  const link = el("a", { href: URL.createObjectURL(blob), download: filename });
  link.click();
  URL.revokeObjectURL(link.href);
}

// ---------- nav ----------

async function loadNav() {
  const list = document.getElementById("table-list");
  try {
    const { tables } = await api("/tables");
    list.replaceChildren(...tables.map((t) =>
      el("li", {}, el("a", { href: `#/tables/${t.schema}/${t.name}`, "data-route": `tables/${t.schema}/${t.name}` }, t.name))));
  } catch (error) {
    list.replaceChildren(el("li", { class: "error" }, error.message));
  }
}

function markActive(route) {
  document.querySelectorAll("nav a[data-route]").forEach((a) =>
    a.classList.toggle("active", (route.startsWith("runs/") ? "workloads" : route || "workloads").startsWith(a.dataset.route)));
}

// ---------- views ----------

async function homeView() {
  const { tables } = await api("/tables");
  render(
    el("h1", {}, "Catalog"),
    el("p", { class: "sub" }, "Browse tables, open a sequence or structure, or query with SQL."),
    resultTable(["table", "columns"], tables.map((t) => [`${t.schema}.${t.name}`, t.columns.join(", ")])),
  );
  view.querySelectorAll("tbody tr").forEach((tr, i) => {
    const first = tr.firstChild;
    first.replaceChildren(el("a", { href: `#/tables/${tables[i].schema}/${tables[i].name}` }, first.textContent));
  });
}

// ---------- table filters ----------
// Active filters live in the hash as repeated `filter=<column>:<value>` (bare `<column>` = null),
// the same form the API takes, so a filtered view is a shareable link.

function readFilters(params) {
  return new Map(params.getAll("filter").map((f) => {
    const i = f.indexOf(":");
    return i < 0 ? [f, null] : [f.slice(0, i), f.slice(i + 1)];
  }));
}

function filterQuery(filters, except = null) {
  const params = new URLSearchParams();
  for (const [column, value] of filters) {
    if (column !== except) params.append("filter", value === null ? column : `${column}:${value}`);
  }
  return params;
}

// One column's filter: a <select> of its distinct values, fetched on first focus and narrowed by the
// other filters. A column with more values than the API returns becomes a type-to-search box instead.
function filterControl(schema, name, column, filters, apply) {
  const active = filters.has(column);
  const current = filters.get(column);
  const label = (v) => (v === null ? "(null)" : v);
  let choices = active ? [current] : [];
  const select = el("select", { "aria-label": `filter ${column}`, class: active ? "active" : "" },
    el("option", { value: "" }, "all"),
    choices.map((v, i) => el("option", { value: String(i), selected: "" }, label(v))));
  select.addEventListener("change", () => apply(column, select.value === "" ? undefined : choices[Number(select.value)]));
  select.addEventListener("focus", async () => {
    let body;
    try {
      body = await api(`/tables/${schema}/${name}/columns/${column}/values?${filterQuery(filters, column)}`);
    } catch (error) {
      return select.append(el("option", { disabled: "" }, `error: ${error.message}`));
    }
    const { values, truncated } = body;
    if (truncated) return select.replaceWith(searchBox(column, values, current, apply));
    choices = values;
    select.replaceChildren(el("option", { value: "" }, "all"),
      ...values.map((v, i) => el("option", { value: String(i), ...(active && v === current ? { selected: "" } : {}) }, label(v))));
  }, { once: true });
  return select;
}

function searchBox(column, values, current, apply) {
  const listId = `values-${column}`;
  const input = el("input", { list: listId, placeholder: "type, then Enter", "aria-label": `filter ${column}`, value: current ?? "" });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(column, input.value === "" ? undefined : input.value); });
  queueMicrotask(() => input.focus());
  return el("span", {}, input, el("datalist", { id: listId }, values.filter((v) => v !== null).map((v) => el("option", { value: v }))));
}

// ---------- table sort ----------
// `sort=<column>` (ascending) or `sort=-<column>` (descending) in the hash, the form the API takes.
// Clicking a header cycles that column: ascending → descending → off (primary-key order).

function nextSort(sort, column) {
  if (sort === column) return `-${column}`;
  if (sort === `-${column}`) return "";
  return column;
}

function sortHeader(column, sort, onSort) {
  const arrow = sort === column ? " ▲" : sort === `-${column}` ? " ▼" : "";
  const label = arrow ? (arrow === " ▲" ? "sorted ascending" : "sorted descending") : "not sorted";
  return el("button", { class: `sort${arrow ? " active" : ""}`, title: `sort by ${column} (${label})`,
    onclick: () => onSort(nextSort(sort, column)) }, column, arrow);
}

// Machine ids (uuids, handle, content_hash) are hidden unless the hash has `ids=show`. The page
// always fetches them, because links need them; the toggle only decides what is drawn and exported.
async function tableView(schema, name, params) {
  const offset = Math.max(0, Number(params.get("offset")) || 0);
  const filters = readFilters(params);
  const sort = params.get("sort") || "";
  const showIds = params.get("ids") === "show";
  const viewQuery = (f = filters, s = sort, i = showIds) => {
    const q = filterQuery(f); if (s) q.set("sort", s); if (i) q.set("ids", "show"); return q;
  };
  const query = viewQuery();
  const withFilters = (path, f = query) => [path, String(f)].filter(Boolean).join(path.includes("?") ? "&" : "?");
  const fetchQuery = viewQuery(); fetchQuery.set("ids", "show");
  const page = await api(withFilters(`/tables/${schema}/${name}/rows?limit=${PAGE_SIZE}&offset=${offset}`, fetchQuery));
  const hidden = new Set(showIds ? [] : page.hidden_columns);
  const exportQuery = viewQuery(); exportQuery.set("ids", showIds ? "show" : "hide");
  const last = Math.min(offset + page.rows.length, page.total);
  // a filter or sort change goes back to page 1; paging keeps both
  const show = (o, f = filters, s = sort, i = showIds) => { location.hash = withFilters(`#/tables/${schema}/${name}?offset=${o}`, viewQuery(f, s, i)); };
  const apply = (column, value) => {  // value undefined clears the column's filter; a change goes back to page 1
    const next = new Map(filters);
    if (value === undefined) next.delete(column); else next.set(column, value);
    show(0, next);
  };
  const filterable = new Set(page.filterable);
  const filterRow = el("tr", { class: "filters" }, page.columns.filter((c) => !hidden.has(c)).map((c) =>
    el("th", {}, filterable.has(c) ? filterControl(schema, name, c, filters, apply) : null)));
  render(
    el("h1", {}, name),
    el("p", { class: "sub" }, `${schema}.${name} · ${page.total} row${page.total === 1 ? "" : "s"}${filters.size ? " (filtered)" : ""}`),
    el("div", { class: "toolbar" },
      el("button", { class: "btn", onclick: () => show(offset - PAGE_SIZE), ...(offset === 0 ? { disabled: "" } : {}) }, "← Prev"),
      el("span", { class: "muted" }, page.total ? `${offset + 1}–${last} of ${page.total}` : "empty"),
      el("button", { class: "btn", onclick: () => show(offset + PAGE_SIZE), ...(last >= page.total ? { disabled: "" } : {}) }, "Next →"),
      filters.size ? el("button", { class: "btn", onclick: () => show(0, new Map()) }, `Clear filters (${filters.size})`) : null,
      el("button", { class: "btn", title: "uuids, handle and content_hash",
        onclick: () => show(offset, filters, sort, !showIds) }, showIds ? "Hide ids" : "Show ids"),
      el("a", { class: "btn", href: withFilters(`/api/tables/${schema}/${name}/export.csv`, exportQuery) }, "Export CSV"),
      el("a", { class: "btn", href: withFilters(`/api/tables/${schema}/${name}/export.tsv`, exportQuery) }, "Export TSV")),
    resultTable(page.columns, page.rows, name, filterRow,
      (c) => (filterable.has(c) ? sortHeader(c, sort, (s) => show(0, filters, s)) : c), hidden),
    page.rows.length ? null : el("p", { class: "muted" }, filters.size ? "No rows match these filters." : "No rows."),
  );
}

function residues(sequence) {
  const lines = [];
  for (let i = 0; i < sequence.length; i += 60) {
    const chunk = sequence.slice(i, i + 60).match(/.{1,10}/g).join(" ");
    lines.push(el("div", {}, el("span", { class: "num" }, i + 1), chunk));
  }
  return el("pre", { class: "residues" }, lines);
}

function features(list) {
  return resultTable(
    ["type", "start", "end", "strand", "qualifiers"],
    list.map((f) => [f.type, f.start + 1, f.end, f.strand, Object.entries(f.qualifiers).map(([k, v]) => `${k}=${v.join("; ")}`).join(" · ")]),
  );
}

async function sequenceView(id) {
  const s = await api(`/sequences/${id}`);
  const { features: featureList, ...otherAnnotations } = s.annotations ?? {};
  const facts = [
    ["id", s.item_id], ["kind", s.run_id ? "generated" : "imported"], ["source", s.source],
    ["organism", s.organism], ["length", `${s.sequence.length} residues`],
  ];
  render(
    el("h1", {}, otherAnnotations.protein_name ?? otherAnnotations.description ?? otherAnnotations.accession ?? "Sequence"),
    el("p", { class: "sub mono" }, s.item_id),
    el("dl", {}, facts.filter(([, v]) => v).map(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]),
      // what the run item it came from was given: a parent sequence, a backbone, or both
      s.parents?.length ? [el("dt", {}, "made from"),
        el("dd", {}, s.parents.map((p, i) => [i ? ", " : "",
          el("a", { href: `#/${p.kind === "structure" ? "structures" : "sequences"}/${p.id}` }, p.hid)]))] : []),
    el("div", { class: "toolbar" }, ["fasta", "genbank", "csv"].map((f) =>
      el("a", { class: "btn", href: `/api/sequences/${id}/export?format=${f}` }, `Download ${f.toUpperCase()}`))),
    el("section", {}, el("h2", {}, "Sequence"), residues(s.sequence)),
    s.structures.length ? el("section", {}, el("h2", {}, "Structures"),
      el("ul", {}, s.structures.map((st) => el("li", {}, el("a", { href: `#/structures/${st.id}` }, st.id), ` (${st.format})`)))) : null,
    Object.keys(otherAnnotations).length ? el("section", {}, el("h2", {}, "Annotations"), el("pre", {}, JSON.stringify(otherAnnotations, null, 2))) : null,
    featureList?.length ? el("section", {}, el("h2", {}, `Features (${featureList.length})`), features(featureList)) : null,
  );
}

function chainsTable(chains) {
  const rows = chains.map((c) => [c.id, c.is_protein ? "protein" : "other", c.sequence.length, c.sequence]);
  return resultTable(["chain", "type", "length", "sequence"], rows);
}

async function structureView(id) {
  const st = await api(`/structures/${id}`);
  const meta = st.metadata ?? {};
  const fileUrl = `/api/structures/${id}/export?format=${st.format}`;
  const viewer = el("div", { id: "viewer" });
  const facts = [
    ["title", meta.title], ["method", meta.method], ["resolution", meta.resolution && `${meta.resolution} Å`],
    ["organism", meta.organism], ["format", st.format],
  ];
  render(
    el("h1", {}, meta.pdb_id ? `Structure ${meta.pdb_id}` : "Structure"),
    el("p", { class: "sub mono" }, st.id),
    el("dl", {}, facts.filter(([, v]) => v).map(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]),
      st.sequence_id  // an imported structure has none; set when paired with a sequence or model-generated
        ? [el("dt", {}, "linked sequence"), el("dd", {}, el("a", { href: `#/sequences/${st.sequence_id}` }, st.sequence_id))]
        : null,
      el("dt", {}, "storage"), el("dd", { class: "mono" }, st.storage_uri)),
    el("div", { class: "toolbar" }, el("a", { class: "btn", href: fileUrl }, `Download ${st.format.toUpperCase()}`)),
    st.chains
      ? el("section", {}, el("h2", {}, `Chains (${st.chains.length})`), chainsTable(st.chains))
      : el("p", { class: "muted" }, "The structure file is missing from storage, so there are no chain details."),
    el("section", {}, el("h2", {}, "3D view"), viewer),
  );
  const data = await api(`/structures/${id}/export?format=${st.format}`);
  if (!window.$3Dmol) {
    viewer.replaceWith(el("pre", {}, truncate(data, 5000)));
    return;
  }
  const v = $3Dmol.createViewer(viewer, { backgroundColor: "white" });
  v.addModel(data, st.format);
  showStructure(v, "spectrum");
  v.zoomTo();
  v.render();
}

function queryView() {
  const input = el("textarea", { spellcheck: "false", "aria-label": "SQL" },
    sessionStorage.getItem("protops.sql") ?? "SELECT source, organism, count(*) AS n\nFROM sequences\nGROUP BY source, organism\nORDER BY n DESC");
  const output = el("div");
  const body = () => JSON.stringify({ sql: input.value });

  async function run() {
    sessionStorage.setItem("protops.sql", input.value);
    output.replaceChildren(el("p", { class: "muted" }, "Running…"));
    try {
      const r = await api("/query", { method: "POST", headers: { "Content-Type": "application/json" }, body: body() });
      output.replaceChildren(
        el("p", { class: "muted" }, `${r.row_count} rows${r.truncated ? " (truncated at the row cap)" : ""}`),
        resultTable(r.columns, r.rows));
    } catch (error) {
      output.replaceChildren(el("p", { class: "error" }, error.message));
    }
  }

  async function exportAs(ext) {
    const response = await fetch(`/api/query/export.${ext}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: body() });
    if (!response.ok) return output.replaceChildren(el("p", { class: "error" }, (await response.json()).detail));
    download(await response.blob(), `query.${ext}`);
  }

  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) run(); });
  render(
    el("h1", {}, "SQL console"),
    el("p", { class: "sub" }, "Read-only: one SELECT or WITH statement, 5 s timeout, 1000-row cap. Ctrl+Enter runs."),
    input,
    el("div", { class: "toolbar" },
      el("button", { class: "btn primary", onclick: run }, "Run"),
      el("button", { class: "btn", onclick: () => exportAs("csv") }, "Export CSV"),
      el("button", { class: "btn", onclick: () => exportAs("tsv") }, "Export TSV")),
    output,
  );
}

// ---------- import sequences ----------

// Same suffix → format map as protops_catalog.importing.SUFFIX_FORMATS.
const SUFFIX_FORMATS = { fasta: "fasta", fa: "fasta", faa: "fasta", gb: "genbank", gbk: "genbank", gp: "genbank",
  gpff: "genbank", genbank: "genbank", csv: "csv" };

function importView() {
  const file = el("input", { type: "file", accept: Object.keys(SUFFIX_FORMATS).map((s) => `.${s}`).join(","),
    "aria-label": "sequence file" });
  const format = el("select", { "aria-label": "format" }, ["fasta", "genbank", "csv"].map((f) => el("option", { value: f }, f)));
  const output = el("div");
  file.addEventListener("change", () => {
    const guess = SUFFIX_FORMATS[file.files[0]?.name.split(".").pop().toLowerCase()];
    if (guess) format.value = guess;
  });

  async function upload() {
    if (!file.files.length) return output.replaceChildren(el("p", { class: "error" }, "Pick a file first."));
    const form = new FormData();
    form.append("file", file.files[0]);
    output.replaceChildren(el("p", { class: "muted" }, "Importing…"));
    try {
      const { items } = await api(`/sequences/import?format=${format.value}`, { method: "POST", body: form });
      output.replaceChildren(
        el("p", {}, `Imported ${items.length} sequence${items.length === 1 ? "" : "s"} from ${file.files[0].name}.`),
        el("div", { class: "scroll" }, el("table", {},
          el("thead", {}, el("tr", {}, ["sequence", "organism", "length", "description"].map((c) => el("th", {}, c)))),
          el("tbody", {}, items.map((s) => el("tr", {},
            el("td", {}, el("a", { href: `#/sequences/${s.item_id}` }, s.hid)),
            el("td", {}, s.organism ?? "—"),
            el("td", {}, `${s.sequence.length} aa`),
            el("td", {}, truncate(s.annotations?.description ?? ""))))))));
    } catch (error) {
      output.replaceChildren(el("p", { class: "error" }, error.message));
    }
  }

  render(
    el("h1", {}, "Import"),
    el("h2", {}, "Sequences"),
    el("p", { class: "sub" }, "A FASTA, GenBank (protein / GenPept, keeps organism and features) or CSV file. " +
      "The format is guessed from the file name; change it if needed."),
    el("div", { class: "toolbar" }, file, format, el("button", { class: "btn primary", onclick: upload }, "Import")),
    output,
    el("h2", {}, "Structure"),
    structureImport(),
  );
}

// A PDB file into the catalog. Usable as `--structures STR-n` in a CLI run: the
// API and the CLI share one store, so a structure uploaded here is a file the CLI can read.
function structureImport() {
  const file = el("input", { type: "file", accept: ".pdb,.ent", "aria-label": "structure file" });
  const output = el("div");

  async function upload() {
    if (!file.files.length) return output.replaceChildren(el("p", { class: "error" }, "Pick a file first."));
    const form = new FormData();
    form.append("file", file.files[0]);
    output.replaceChildren(el("p", { class: "muted" }, "Importing…"));
    try {
      const s = await api("/structures/import?format=pdb", { method: "POST", body: form });
      output.replaceChildren(
        el("p", {}, "Imported ", el("a", { href: `#/structures/${s.structure_id}` }, s.metadata?.title || "the structure"),
          ` — ${s.chains.length} chain${s.chains.length === 1 ? "" : "s"}.`),
        el("p", { class: "muted" }, "Use it in a run with --structures and its STR-n."));
    } catch (error) {
      output.replaceChildren(el("p", { class: "error" }, error.message));
    }
  }

  return el("div", {},
    el("p", { class: "sub" }, "A PDB file. Stored on its own: which sequence goes with it is your call."),
    el("div", { class: "toolbar" }, file, el("button", { class: "btn primary", onclick: upload }, "Import structure")),
    output);
}

// ---------- router ----------

async function route() {
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  markActive(path);
  stopWorkloads();   // its refresh timer runs only while its page is on screen
  try {
    if (!parts.length) workloadsView(view);
    else if (parts[0] === "runs" && parts[1]) runView(view, parts[1]);
    else if (parts[0] === "tables" && parts.length === 1) await homeView();
    else if (parts[0] === "tables" && parts.length === 3) await tableView(parts[1], parts[2], new URLSearchParams(query));
    else if (parts[0] === "sequences" && parts[1]) await sequenceView(parts[1]);
    else if (parts[0] === "structures" && parts[1]) await structureView(parts[1]);
    else if (parts[0] === "query") queryView();
    else if (parts[0] === "import") importView();
    else await homeView();   // unknown route: the catalog's table list
  } catch (error) {
    showError(error);
  }
}

// The header names the API this page is served by (its IP or host:port), so on a lab box or the cloud hub you can tell
// which one you are looking at and what to give `protops login --url`.
document.getElementById("api-address").textContent = `API ${location.host}`;
window.addEventListener("hashchange", route);
loadNav();
route();
