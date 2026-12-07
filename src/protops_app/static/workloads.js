// The Workloads page (merged into the UI): runners, hosts + GPUs, runs, and what needs a human.
// Reads GET /api/v1/snapshot every REFRESH_MS while it is on screen; app.js calls workloadsView() / runView() / stopWorkloads().
// runView is the read-only detail of one run: `run status` text + the run's logs, from /api/v1/runs/{run}/{status,logs}.
// Every value goes through esc() before it is put into the page: names and errors come from outside.
const { workloadsView, runView, stopWorkloads } = (() => {
const REFRESH_MS = 3000;
let timer = null;

const esc = (value) => String(value ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const pill = (word) => `<span class="pill ${esc(word)}">${esc(word)}</span>`;
const bar = (pct) => (pct == null ? "" : `<span class="bar" title="${pct}%"><span style="width:${pct}%"></span></span> ${pct}%`);
const age = (s) => (s == null ? "-" : s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${(s / 3600).toFixed(1)}h`);

function table(headers, rows) {
  if (!rows.length) return '<p class="muted">none</p>';
  return `<table><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr>${rows
    .map((cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join("")}</tr>`)
    .join("")}</table>`;
}

// One row per shard, its number within this run first ("0/3": shard 0 of 3), then the global SHD handle.
const shardsTable = (r) => table(
  ["#", "shard", "status", "runner", "device"],
  r.shards.map((s) => [`<b>${s.index}</b>/${r.n_shards}`, esc(s.hid), pill(s.status), esc(s.runner || ""), esc(s.device || "")]),
);

function draw(data) {
  const attention = data.attention.map((a) => [pill(a.kind), esc(a.run), esc(a.message), (a.command ? `<code>${esc(a.command)}</code>` : '<span class="muted">nothing to do</span>')]);
  document.getElementById("attention-section").hidden = !attention.length;
  document.getElementById("attention").innerHTML = table(["", "run", "why", "to fix"], attention);

  const spend = data.spend || {};
  document.getElementById("spend-section").hidden = !spend.cloud_hosts && !spend.month_usd;
  document.getElementById("spend").innerHTML = `<b>$${(spend.month_usd ?? 0).toFixed(2)}</b> this month (estimate)${
    spend.budget_usd ? ` of $${spend.budget_usd} budget ${bar(Math.min(100, Math.round((100 * spend.month_usd) / spend.budget_usd)))}` : ""
  }, ${spend.cloud_hosts ?? 0} rented host(s) up now. <span class="muted">An estimate from host-hours; the AWS bill is the truth.</span>`;

  document.getElementById("hosts").innerHTML = table(
    ["host", "status", "last seen", "GPUs", "CPU runners"],
    data.hosts.map((h) => [
      `${esc(h.hid)} ${esc(h.name)} <span class="muted">${esc(h.gpu_type || "")}</span>${
        h.usd_per_hour ? ` <span class="pill cloud">${esc(h.instance_type || "cloud")}${h.spot ? " spot" : ""} $${h.usd_per_hour}/h</span>` : ""
      }`, pill(h.status), age(h.last_seen_s),
      h.devices.map((d) => `<span class="device"><b>${esc(d.device)}</b> ${
        d.shard ? `${esc(d.runner || "?")} ${esc(d.run)}/${esc(d.shard)} ${bar(d.progress)}` : d.held ? "held" : pill("free")
      }</span>`).join("") || '<span class="muted">none</span>',
      esc(h.cpu_runners.join(", ") || "-"),
    ]),
  );

  document.getElementById("runners").innerHTML = table(
    ["runner", "host", "run", "role", "by", "state", "heartbeat", "working on", "last error"],
    data.runners.map((r) => [
      esc(r.hid), esc(r.host), esc(r.run || "-"), esc(r.role || "-"), esc(r.started_by || "-"),
      `${pill(r.state)}${r.exit_reason ? ` <span class="muted">${esc(r.exit_reason)}</span>` : ""}`,
      age(r.heartbeat_s), esc(r.working_on.join(", ") || "-"), `<span class="muted">${esc(r.last_error || "")}</span>`,
    ]),
  );

  document.getElementById("runs").innerHTML = table(
    ["run", "started", "gpu", "status", "model", "progress", "shards", "error", ""],
    data.runs.map((r) => [
      `<a href="#/runs/${esc(r.hid)}">${esc(r.hid)}</a>`, startedCell(r.started_at), esc(r.gpu || "cpu"), pill(r.status), `${esc(r.model)} <span class="muted">${esc(r.task)}</span>`,
      r.total ? `${bar(Math.round((100 * r.processed) / r.total))} ${r.processed}/${r.total}` : `${r.produced} produced`,
      shardsTable(r),
      `<span class="muted">${esc(r.error || "")}</span>`,
      FINISHED.includes(r.status) ? `<button class="btn" data-clear="${esc(r.hid)}" title="hide from this page (the data stays)">clear</button>` : "",
    ]),
  );
}

// "Clear" hides finished runs from this table only; their data, the CLI and the run page stay.
const FINISHED = ["succeeded", "failed", "cancelled"];
async function clearRuns(path) {
  const response = await fetch(`/api/v1/runs/${path}`, { method: "POST" });
  const stamp = document.getElementById("refreshed");
  if (!response.ok) stamp.textContent = `can't clear: ${response.status} ${(await response.json().catch(() => ({}))).detail ?? response.statusText}`;
  else refresh();
}

// "2026-11-19 12:32" in the viewer's time zone, the full time on hover; a run no runner has begun says so.
function startedCell(iso) {
  if (!iso) return '<span class="muted">not started</span>';
  const d = new Date(iso), p = (n) => String(n).padStart(2, "0");
  return `<span title="${esc(d.toLocaleString())}">${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}</span>`;
}

const SKELETON = `
  <h1>Workloads</h1>
  <p class="sub">What the runners are doing right now. <span id="refreshed" class="muted">loading…</span></p>
  <div class="workloads">
    <section id="attention-section"><h2>Needs attention</h2><p class="muted">Runs that are stuck or failed, and the command that fixes each.</p><div id="attention"></div></section>
    <section><h2>Runs</h2><p class="muted">Every run, with its status, progress and the shards it is split into. <button class="btn" id="clear-finished">Clear all finished</button></p><div id="runs"></div></section>
    <section id="spend-section" hidden><h2>Cloud spend</h2><p class="muted">What the cloud GPUs of this hub have cost so far.</p><div id="spend"></div></section>
    <section><h2>Hosts &amp; GPUs</h2><p class="muted">The machines that can run work and the GPUs on them.</p><div id="hosts"></div></section>
    <section><h2>Runners</h2><p class="muted">The processes that pick up a run's shards, one per run.</p><div id="runners"></div></section>
  </div>`;

async function refresh() {
  const stamp = document.getElementById("refreshed");
  if (!stamp) return stopWorkloads();   // the page was left between two ticks
  try {
    const response = await fetch("/api/v1/snapshot");
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    draw(await response.json());
    stamp.textContent = `refreshed ${new Date().toLocaleTimeString()}`;
  } catch (error) {
    stamp.textContent = `can't reach the API: ${error.message} (retrying)`;
  }
}

function stopWorkloads() {
  clearInterval(timer);
  timer = null;
}

function workloadsView(root) {
  stopWorkloads();
  root.innerHTML = SKELETON;   // a fixed string, no data in it
  refresh();
  timer = setInterval(refresh, REFRESH_MS);
  document.getElementById("clear-finished").onclick = () => clearRuns("clear");
  document.getElementById("runs").onclick = (event) => {   // one listener: the table is rebuilt every refresh
    const hid = event.target.dataset?.clear;
    if (hid) clearRuns(`${encodeURIComponent(hid)}/clear`);
  };
}

const MAX_PREVIEW_BYTES = 5e6;   // a bigger file is downloaded, not drawn
const LOG_LINES = 200;   // the last lines per source; the CLI (`protops run logs`) has the rest

// Text nodes only: status text and log lines come from runs and models.
function runView(root, hid) {
  stopWorkloads();
  const text = document.createElement("pre");
  const logs = document.createElement("div");
  const stamp = document.createElement("span");
  stamp.className = "muted";
  const heading = document.createElement("h1");
  heading.textContent = hid;
  const back = document.createElement("a");
  back.href = "#/";
  back.textContent = "← Workloads";
  const sub = document.createElement("p");
  sub.className = "sub";
  sub.append(back, " · ", stamp);
  const actions = document.createElement("div");   // results and the report: what you came for, one click
  actions.className = "toolbar";
  const structures = document.createElement("section");   // the files this run produced
  const viewerBox = document.createElement("section");   // one 3D viewer, shown on click and kept outside the list so refreshes don't reset it
  viewerBox.hidden = true;
  root.replaceChildren(heading, sub, actions, text, structures, viewerBox, logs);

  const get = async (path) => {
    const response = await fetch(`/api/v1/runs/${encodeURIComponent(hid)}/${path}`);
    if (!response.ok) throw new Error(`${response.status} ${(await response.json().catch(() => ({}))).detail ?? response.statusText}`);
    return response.json();
  };
  const downloadResult = async (format) => {
    try {
      const reply = await get(`result?format=${format}`);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([reply.body], { type: "text/plain" }));
      link.download = `${hid}.${format === "fasta" ? "fasta" : format}`;
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (error) {
      stamp.textContent = `can't download: ${error.message}`;
    }
  };
  let shown = "";   // rebuilt only when it changes, so a click is never swallowed by a refresh
  const showActions = (status) => {
    const state = `${Boolean(status.produced_count)}${status.text.includes("report:")}`;
    if (state === shown) return;
    shown = state;
    const buttons = ["csv", "fasta", "json"].map((format) => {
      const button = document.createElement("button");
      button.className = "btn";
      button.textContent = `Download ${format.toUpperCase()}`;
      button.disabled = !status.produced_count;
      button.onclick = () => downloadResult(format);
      return button;
    });
    const report = document.createElement("a");
    report.className = "btn";
    report.textContent = "Report";
    report.href = `/api/v1/storage/object?uri=${encodeURIComponent(`runs/${hid}/report.html`)}`;
    report.target = "_blank";
    actions.replaceChildren(...buttons, ...(status.text.includes("report:") ? [report] : []));
  };
  let viewer = null;   // created on the first click: a big run never builds one viewer per row
  const preview = async (row) => {
    const title = document.createElement("h2");
    title.textContent = `${row.hid} · 3D`;
    const note = document.createElement("p");
    note.className = "muted";
    const canvas = document.createElement("div");
    canvas.id = "viewer";   // style.css sizes it (460px, as in the catalog's structure page)
    viewerBox.hidden = false;
    viewerBox.replaceChildren(title, note, canvas);
    viewerBox.scrollIntoView({ block: "nearest" });
    viewer = null;
    try {
      if (!window.$3Dmol) throw new Error("the 3D library did not load (/vendor/3Dmol-min.js)");
      const response = await fetch(`/api/v1/structures/${encodeURIComponent(row.hid)}`);
      if (!response.ok) throw new Error(`${response.status} ${(await response.json().catch(() => ({}))).detail ?? response.statusText}`);
      const size = Number(response.headers.get("content-length") ?? 0);
      if (size > MAX_PREVIEW_BYTES) throw new Error(`too large to preview (${(size / 1e6).toFixed(1)} MB); download it instead`);
      const data = await response.text();
      if (data.length > MAX_PREVIEW_BYTES) throw new Error(`too large to preview (${(data.length / 1e6).toFixed(1)} MB); download it instead`);
      viewer = $3Dmol.createViewer(canvas, { backgroundColor: "white" });
      viewer.addModel(data, row.format);
      if (!viewer.getModel().selectedAtoms({}).length) throw new Error("no atoms found: the file could not be parsed");
      showStructure(viewer, "chain");
      viewer.zoomTo();
      viewer.render();
    } catch (error) {
      canvas.remove();
      note.textContent = `can't preview ${row.hid}: ${error.message}`;
    }
  };
  let listed = "";   // the handles on screen; the list is rebuilt only when they change
  const showStructures = (rows) => {
    const key = rows.map((r) => r.hid).join();
    if (key === listed) return;
    listed = key;
    const title = document.createElement("h2");
    title.textContent = `Structures (${rows.length})`;
    if (!rows.length) {
      const none = document.createElement("p");
      none.className = "muted";
      none.textContent = "none yet: this run has produced no structure files";
      return structures.replaceChildren(title, none);
    }
    const grid = document.createElement("table");
    const head = grid.insertRow();
    for (const name of ["structure", "format", "input sequence", "", ""]) head.append(Object.assign(document.createElement("th"), { textContent: name }));
    for (const row of rows) {
      const line = grid.insertRow();
      line.insertCell().textContent = row.hid;
      line.insertCell().textContent = row.format;
      line.insertCell().textContent = row.sequence ?? "-";
      const link = document.createElement("a");   // same-origin GET: the API sends it as an attachment named STR-n.<format>
      link.href = `/api/v1/structures/${encodeURIComponent(row.hid)}`;
      link.download = `${row.hid}.${row.format}`;
      link.textContent = "download";
      line.insertCell().append(link);
      const view = document.createElement("button");
      view.className = "btn";
      view.textContent = "view 3D";
      view.onclick = () => preview(row);
      line.insertCell().append(view);
    }
    structures.replaceChildren(title, grid);
  };
  const tick = async () => {
    if (!text.isConnected) return stopWorkloads();   // the page was left between two ticks
    try {
      const [status, logReply, found] = await Promise.all([get("status"), get("logs"),
        fetch(`/api/v1/structures?run=${encodeURIComponent(hid)}`).then((r) => (r.ok ? r.json() : { structures: [] }))]);
      text.textContent = status.text;
      showStructures(found.structures);
      showActions(status);
      logs.replaceChildren(...Object.entries(logReply.sources).flatMap(([name, lines]) => {
        const title = document.createElement("h2");
        title.textContent = `log · ${name}${lines.length > LOG_LINES ? ` (last ${LOG_LINES} of ${lines.length})` : ""}`;
        const body = document.createElement("pre");
        body.textContent = lines.slice(-LOG_LINES).map((l) => `${l.time}  ${l.text}`).join("\n") || "(empty)";
        return [title, body];
      }));
      stamp.textContent = status.terminal ? `${status.status} · finished` : `${status.status} · refreshed ${new Date().toLocaleTimeString()}`;
      if (status.terminal) stopWorkloads();
    } catch (error) {
      stamp.textContent = `can't read ${hid}: ${error.message}`;
      if (String(error.message).startsWith("404")) stopWorkloads();
    }
  };
  tick();
  timer = setInterval(tick, REFRESH_MS);
}

return { workloadsView, runView, stopWorkloads };
})();
