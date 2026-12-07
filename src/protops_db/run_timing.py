"""Timing derived from a RUN row on read, for `protops run status`: elapsed time and a linear ETA. Nothing here is stored.

Shared by everything that shows run progress: the `protops run status`
CLI output and the orchestrator's live HTML report. It lives next to the
run record, not in either of them, so neither has to import the other.

Example:
    >>> format_duration(eta_seconds(run, now))   # a running run, 42,300 / 100,000 produced after 6m 12s
    '8m 27s'
"""

from datetime import datetime

from protops_core.durations import format_duration  # noqa: F401  (re-exported: it moved to protops-core)
from protops_db.models import Run


def elapsed_seconds(run: Run, now: datetime) -> float | None:
    """Seconds since `started_at`, stopping at `finished_at` once the run ended; None before it started."""
    if run.started_at is None:
        return None
    return ((run.finished_at or now) - run.started_at).total_seconds()


def eta_seconds(run: Run, now: datetime) -> float | None:
    """Seconds left at the current linear rate: `(total_expected - produced) / (produced / elapsed)`.

    None when there's nothing to extrapolate: the run isn't running,
    `total_expected` is null (open-ended generation), or nothing is produced yet.
    """
    elapsed = elapsed_seconds(run, now)
    if run.status != "running" or run.total_expected is None or not run.produced_count or not elapsed:
        return None
    rate = run.produced_count / elapsed
    return max(run.total_expected - run.produced_count, 0) / rate
