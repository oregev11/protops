"""What the API answers to the CLI's read commands: finished text, built where the
data is, so a laptop needs no database to ask "how is my run".

    status_reply   `protops run status` (and the facts `run wait` decides on)
    result_reply   `protops run result --format …`: the data, and the notes that go to stderr
    runners_text   `protops runners list`
    runs_text      `protops run list`
"""

import sys

from sqlalchemy.orm import Session

from protops_db.models import TERMINAL_RUN_STATUSES, Run
from protops_db.runs import list_runs
from protops_db.workloads import db_now, list_runners, runner_shards
from protops_prep import outcome as prep_outcome
from protops_service.views.results import FORMATS, count_structure_only, format_results, run_result_records
from protops_service.views.runners import format_runners
from protops_service.views.runs import format_run_list
from protops_service.views.status import format_status
from protops_wire.dto import ResultReply, StatusReply
from protops_wire.errors import Conflict


def status_reply(session: Session, run: Run) -> StatusReply:
    """The `run status` text as of the DB's clock, and the run's state."""
    return StatusReply(text=format_status(run, db_now(session)), hid=run.hid, status=run.status,
                       terminal=run.status in TERMINAL_RUN_STATUSES, produced_count=run.produced_count,
                       error_summary=run.error_summary)


def result_reply(session: Session, run: Run, fmt: str) -> ResultReply:
    """The run's outputs in `fmt` (fasta, csv or json), and the notes `protops run result` prints on stderr."""
    if fmt not in FORMATS:
        raise Conflict(f"unknown format {fmt!r}; use one of {', '.join(FORMATS)}")
    records = run_result_records(session, run)
    notes = []
    if fmt == "fasta" and (skipped := count_structure_only(records)):
        notes.append(f"protops: {skipped} structure-only result(s) have no sequence, so FASTA leaves them out; "
                     "use --format csv or json")
    prep = prep_outcome.merge(run.prep, [shard.prep for shard in run.shards])
    for entry in (prep or {}).get("skipped") or []:
        notes.append(f"protops: {entry['input']}: skipped by bleaching ({entry['step']}: {entry['reason']}), no result")
    return ResultReply(body=format_results(records, fmt), notes=notes)


def runners_text(session: Session, run_id=None, alive: bool = False) -> str:
    rows = [(r, runner_shards(session, r.id)) for r in list_runners(session, run_id=run_id, alive=alive)]
    return format_runners(rows, db_now(session)) if rows else "no runners"


def runs_text(session: Session, status: str | None = None, model: str | None = None) -> str:
    return format_run_list(list_runs(session, status=status, model=model))
