"""RUN record operations.

Plain functions over a caller-owned `Session`; none of them commit, so the
orchestrator can write a poll's rows and progress in one transaction.
Timestamps follow the run record rules: `started_at` when a run first goes
`running`, `finished_at` when it reaches a terminal status.
"""

import uuid
from datetime import datetime, timezone

from collections.abc import Iterable
from typing import NamedTuple

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from protops_core.tasks import get_task
from protops_db.models import RUN_STATUSES, TERMINAL_RUN_STATUSES, Run, RunInput, RunInputPart


class RunNotFoundError(LookupError):
    pass


class InvalidRunTransitionError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_run(
    session: Session,
    *,
    model_name: str,
    model_version: str,
    task: str,
    params: dict,
    git_sha: str | None = None,
    prep: dict | None = None,
    gpu: str | None = None,
    n_shards: int = 1,
    submitted_by: str | None = None,
    model_image: str | None = None,
    model_endpoint: str | None = None,
    model_pin: dict | None = None,
    request: dict | None = None,
    build_record: dict | None = None,
    model_image_pinned: bool = False,
    reproduced_from: uuid.UUID | None = None,
) -> Run:
    """Add a new `queued` RUN (flushed, so `run.id` is set; not committed). `task` must be a
    registered task (`protops_core.tasks`); raises `UnknownTaskError` otherwise. `gpu`, `n_shards`,
    `submitted_by`, `model_image` / `model_endpoint` (+ its `model_pin`), `request` and the `build_record` of the model image make the row
    the whole job a runner starts from. `reproduced_from` is the id of the run this one copies.

    Example:
        >>> run = create_run(session, model_name="mock-model", model_version="0.2.0", task="score", params={})
        >>> session.commit(); run.status
        'queued'
    """
    get_task(task)
    run = Run(
        model_name=model_name,
        model_version=model_version,
        task=task,
        params=params,
        status="queued",
        git_sha=git_sha,
        prep=prep,
        gpu=gpu,
        n_shards=n_shards,
        submitted_by=submitted_by,
        model_image=model_image,
        model_endpoint=model_endpoint,
        model_pin=model_pin,
        request=request,
        build_record=build_record,
        reproduced_from=reproduced_from,
        model_image_pinned=model_image_pinned,
    )
    session.add(run)
    session.flush()
    return run


def get_run(session: Session, run_id: uuid.UUID) -> Run:
    """The RUN with `run_id`; raises `RunNotFoundError` if there is none."""
    run = session.get(Run, run_id)
    if run is None:
        raise RunNotFoundError(f"no run {run_id}")
    return run


def list_runs(session: Session, status: str | None = None, model: str | None = None) -> list[Run]:
    """Runs newest first, optionally filtered by `status` and/or `model` (the model name)."""
    query = select(Run).order_by(Run.created_at.desc())
    if status is not None:
        query = query.where(Run.status == status)
    if model is not None:
        query = query.where(Run.model_name == model)
    return list(session.scalars(query))


class InputItem(NamedTuple):
    """One item a run's model receives: what it was given, as `(kind, ref_id)` pairs.

    `item_id` is the model's id for the item ("1", "2", …), stored as `run_inputs.item`.
    `kind` is a registered input kind (`protops_db.kinds`): `sequence`, `structure`, and
    whatever a later model takes. One item can hold several kinds at once — a sequence and
    the backbone to score it against, and in future an MSA alongside them. `id` is the
    item's `run_inputs` row (`IPT-n`) once it is stored; outputs point at it.

    Example:
        >>> item = InputItem("1", [(kinds.SEQUENCE, seq.id), (kinds.STRUCTURE, target.id)])
        >>> item.one(kinds.STRUCTURE)
        UUID('…')
    """

    item_id: str
    refs: tuple[tuple[str, uuid.UUID], ...] = ()
    id: uuid.UUID | None = None

    def one(self, kind: str) -> uuid.UUID | None:
        """The item's single ref of `kind`, or None when it got none. Items hold at most
        one ref per kind (`run_input_parts` enforces it)."""
        return next((ref_id for k, ref_id in self.refs if k == kind), None)


def add_run_inputs(session: Session, run_id: uuid.UUID, items: Iterable[InputItem]) -> list[RunInput]:
    """Record the run's input manifest: one `RunInput` (`IPT-n`) per item, with one
    `RunInputPart` per `(kind, ref_id)` it was given. Flushed, not
    committed; handles are numbered in item order. An item given nothing records nothing.

    Example:
        >>> [i.hid for i in add_run_inputs(session, run.id, [InputItem("1", ((kinds.SEQUENCE, seq.id),))])]
        ['IPT-1']
    """
    rows = [
        RunInput(run_id=run_id, item=item.item_id,
                 parts=[RunInputPart(input_type=kind, ref_id=ref_id) for kind, ref_id in item.refs])
        for item in items
        if item.refs
    ]
    session.add_all(rows)  # one batched INSERT per table, in item order, so IPT-n follows it
    session.flush()
    return rows


def get_run_inputs(session: Session, run_id: uuid.UUID) -> dict[str, InputItem]:
    """The run's input manifest as `{item_id: InputItem}` (each with its `run_inputs.id`):
    what a model output's `item_id` resolves to, and so what every output of that item was
    made from.

    Ordered by (length, item): the job maker numbers items 1..n, so they come
    out as 1, 2, … 10, not 1, 10, 2. Within an item, refs are ordered by kind.

    Example:
        >>> get_run_inputs(session, run.id)["1"].one(kinds.STRUCTURE)
        UUID('…')
    """
    query = (
        select(RunInput)
        .where(RunInput.run_id == run_id)
        .options(selectinload(RunInput.parts))
        .order_by(func.length(RunInput.item), RunInput.item)
    )
    return {
        row.item: InputItem(row.item, tuple((p.input_type, p.ref_id) for p in row.parts), row.id)
        for row in session.scalars(query)
    }


def get_input_item(session: Session, input_item_id: uuid.UUID) -> InputItem | None:
    """One stored input item by its `run_inputs.id` (an output's `input_item_id`), or None.

    Example:
        >>> get_input_item(session, design.input_item_id).one(kinds.STRUCTURE)
        UUID('…')
    """
    row = session.get(RunInput, input_item_id)
    if row is None:
        return None
    return InputItem(row.item, tuple((p.input_type, p.ref_id) for p in row.parts), row.id)


def set_run_endpoint(session: Session, run_id: uuid.UUID, model_endpoint: str) -> None:
    """Record the container URL the run is served from: what `resume` reconnects to."""
    get_run(session, run_id).model_endpoint = model_endpoint


def set_run_status(
    session: Session,
    run_id: uuid.UUID,
    status: str,
    *,
    error_summary: str | None = None,
    log_uri: str | None = None,
) -> Run:
    """Move a run to `status`. Sets `started_at` on the first `running` and `finished_at`
    on a terminal status; raises `InvalidRunTransitionError` once the run is terminal.

    Example:
        >>> set_run_status(session, run.id, "failed", error_summary="container unreachable")
        >>> session.commit()
    """
    if status not in RUN_STATUSES:
        raise ValueError(f"unknown run status {status!r}")
    run = get_run(session, run_id)
    if run.status in TERMINAL_RUN_STATUSES:
        raise InvalidRunTransitionError(f"run {run_id} is already {run.status}")
    run.status = status
    if status == "running" and run.started_at is None:
        run.started_at = _now()
    if status in TERMINAL_RUN_STATUSES:
        run.finished_at = _now()
    if error_summary is not None:
        run.error_summary = error_summary
    if log_uri is not None:
        run.log_uri = log_uri
    return run


def pin_model_image(session: Session, run_id: uuid.UUID, ref: str, build_record: dict | None) -> bool:
    """Make `ref` the run's final model image, once: True when this call did it, False when another start or
    claim got there first (the run then keeps their pin). Not committed. A recorded `build_record` is never replaced.

    Example:
        >>> pin_model_image(session, run.id, "r.io/protops-model-x@sha256:7ff6…", {"git_sha": "8190f80", "dirty": False})
        True
    """
    result = session.execute(
        update(Run).where(Run.id == run_id, Run.model_image_pinned.is_(False)).values(model_image=ref, model_image_pinned=True)
    )
    run = session.get(Run, run_id)
    session.refresh(run)
    if result.rowcount == 1 and build_record and run.build_record is None:
        run.build_record = build_record
    return result.rowcount == 1


def clear_runs(session: Session, run: Run | None = None) -> int:
    """Hide finished runs from the Workloads page: one `run`, or every finished run when it is None.
    Returns how many were hidden. An unfinished run raises `InvalidRunTransitionError`. Does not commit.

    Example:
        clear_runs(session)              # "Clear all finished"
        clear_runs(session, run)         # the row's "clear" button
    """
    if run is not None and run.status not in TERMINAL_RUN_STATUSES:
        raise InvalidRunTransitionError(f"{run.hid} is {run.status}: only a finished run can be cleared")
    match = Run.id == run.id if run is not None else Run.status.in_(TERMINAL_RUN_STATUSES)
    return session.execute(update(Run).where(match, Run.cleared_at.is_(None)).values(cleared_at=_now())).rowcount
