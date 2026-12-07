"""The live run report.

One self-contained HTML file, re-rendered after every poll to the same
storage key, so its link never changes. While the run is live it carries a
`<meta http-equiv="refresh">`, so a browser tab left open keeps up. No JS,
no server.
"""

from datetime import datetime
from html import escape

from protops_db.handles import format_handle
from protops_db.run_timing import elapsed_seconds, eta_seconds, format_duration
from protops_db.models import TERMINAL_RUN_STATUSES, Run
from protops_prep import outcome as prep_outcome

REFRESH_SECONDS = 5


def report_key(run: Run) -> str:
    """The report's storage key, named by the run's handle: `runs/RUN-7/report.html`."""
    return f"runs/{format_handle(run)}/report.html"


def render_report(run: Run, now: datetime, log_url: str | None = None) -> str:
    """The report HTML for `run` as of `now`: pure, RUN in and string out (the caller stores it).

    Example:
        >>> '<meta http-equiv="refresh"' in render_report(running_run, now)   # live runs self-refresh
        True
    """
    live = run.status not in TERMINAL_RUN_STATUSES
    handle = format_handle(run)  # what people use; the uuid is kept for scripts
    target = f" / {run.total_expected:,}" if run.total_expected is not None else ""
    elapsed = elapsed_seconds(run, now)
    eta = eta_seconds(run, now)
    rows = [
        ("Status", run.status),
        ("Model", f"{run.model_name} {run.model_version} ({run.task})"),
        ("Produced by the model", f"{run.produced_count:,}{target}"),
        ("Written by the orchestrator", f"{run.processed_count:,}"),
        ("Elapsed", format_duration(elapsed) if elapsed is not None else "not started"),
    ]
    if eta is not None:
        rows.append(("ETA", f"{format_duration(eta)} remaining"))
    prep = prep_outcome.merge(run.prep, [shard.prep for shard in run.shards])  # recipe + every shard's notes
    if prep:
        rows.append(("Bleaching", prep_outcome.summary(prep)))
    if run.error_summary:
        rows.append(("Error", run.error_summary))
    table = "\n".join(f"<tr><th>{escape(k)}</th><td>{escape(v)}</td></tr>" for k, v in rows)
    log_link = f'<p><a href="{escape(log_url)}">Full run log</a></p>' if log_url else ""
    bleaching = prep_outcome.detail_lines(prep) if prep else []
    bleach_list = ("<h2>Bleaching</h2>\n<ul>\n" + "\n".join(f"<li>{escape(line)}</li>" for line in bleaching)
                   + "\n</ul>") if bleaching else ""
    refresh = f'<meta http-equiv="refresh" content="{REFRESH_SECONDS}">' if live else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">{refresh}
<title>protops {handle}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1e293b; background: #f8fafc; }}
  table {{ border-collapse: collapse; }} th, td {{ padding: .35rem .9rem; text-align: left; border-bottom: 1px solid #e2e8f0; }}
  th {{ color: #64748b; font-weight: 500; }} .status-{escape(run.status)} {{ font-weight: 600; }}
</style></head>
<body>
<h1>protops {handle}</h1>
<p><code>{run.id}</code></p>
<p class="status-{escape(run.status)}">{escape(run.status)}{" — updated " + now.strftime("%Y-%m-%d %H:%M:%S UTC") if live else ""}</p>
<table>
{table}
</table>
{bleach_list}
{log_link}
</body></html>
"""
