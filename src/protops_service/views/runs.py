"""`protops run list`: one line per run, newest first."""

from protops_db.handles import format_handle
from protops_db.models import Run


def format_run_list(runs: list[Run]) -> str:
    """The `run list` text, or `no runs`.

    Example:
        >>> print(format_run_list(runs).splitlines()[0])
        run       status      task      model                     created (UTC)     uuid
    """
    if not runs:
        return "no runs"
    lines = [f"{'run':8}  {'status':10}  {'task':8}  {'model':24}  {'created (UTC)':16}  uuid"]
    for run in runs:
        created = run.created_at.strftime("%Y-%m-%d %H:%M")
        lines.append(f"{format_handle(run):8}  {run.status:10}  {run.task:8}  {run.model_name[:24]:24}  {created:16}  {run.id}")
    return "\n".join(lines)
